# services/telemetry/main.py
"""Telemetry scheduling service.

Owns scheduled + on-demand report jobs (health/fitness and power), decides when
they run, and makes sure a run never interferes with work Alpaca is already
doing:

* If Alpaca is busy the run is deferred (no attempt consumed) and retried later.
* When it does run, the request is handed to Alpaca's own slot queue.
* Failures are retried with exponential backoff, then the job is marked failed.
"""
from __future__ import annotations

import asyncio
import base64
import binascii
import contextlib
import json
import logging
import time
import urllib.parse
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, timedelta
from typing import Any

import aiohttp
import redis.asyncio as redis
from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse

from services.common import jarvis_use, notice_links
from services.common.secrets import secret_matches
from services.telemetry import app_catalog, collector_health, guardian, llm, notices, push, spotify_sync, store
from services.telemetry.alpaca import is_busy
from services.telemetry.config import (
    BUSY_DEFER_SECONDS,
    IDENTITY_SVC,
    INTERNAL_SECRET,
    JOB_LOCK_TTL_SECONDS,
    MAIL_SVC,
    MAX_ATTEMPTS,
    REDIS_URL,
    RETRY_BASE_SECONDS,
    RETRY_MAX_SECONDS,
    SCHEDULER_TICK_SECONDS,
    WORKER_TICK_SECONDS,
)
from services.telemetry.device_tracker import run_device_tracker
from services.telemetry.reports import generate_report
from services.telemetry.schedule import PERIODS, REPORT_TYPES, next_run_at
from services.telemetry.store import get_mailcow_history, save_mailcow_snapshot, utcnow_iso

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s [%(levelname)s] [%(name)s] %(message)s"
)
log = logging.getLogger("telemetry")

from services.common.central_log import install_central_logging  # noqa: E402

install_central_logging("telemetry")

#: When a phone should send a photo again after the check could not run: soon after
#: a passing failure, later while the local model's machine is known to be off.
MEDIA_SCAN_RETRY_S = 60
MEDIA_SCAN_RETRY_OFFLINE_S = 300
# A voice note waits for Whisper, which is slower than a vision check and runs
# on the CPU: a minute is not long enough when a clip is still being read.
AUDIO_SCAN_RETRY_S = 120
# One clip is transcribed once. A day is longer than any outbox retries.
AUDIO_SEEN_SECONDS = 30 * 24 * 3600

#: Most calls and messages the Calls & messages tab gets in one read.
COMMS_MAX = 3000
#: The MailCow overview numbers are collected once an hour.
MAILCOW_HISTORY_INTERVAL_SECONDS = 60 * 60
#: Most events one windowed activity read returns (a day of a busy texter is ~400).
ACTIVITY_WINDOW_MAX = 2000


def _when(value: Any) -> datetime | None:
    try:
        when = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return when if when.tzinfo else when.replace(tzinfo=UTC)


def _window(since: str | None, until: str | None) -> tuple[datetime | None, datetime | None]:
    """The window's bounds; an unreadable bound is a 422, never ignored."""
    bounds = []
    for name, value in (("since", since), ("until", until)):
        if value is None:
            bounds.append(None)
            continue
        when = _when(value)
        if when is None:
            raise HTTPException(status_code=422, detail=f"{name} must be an ISO date and time")
        bounds.append(when)
    return bounds[0], bounds[1]


def _in_window(event: dict[str, Any], start: datetime | None, end: datetime | None) -> bool:
    when = _when(event.get("at"))
    if when is None:
        return False
    return (start is None or when >= start) and (end is None or when < end)

_http: aiohttp.ClientSession | None = None


def _happened_at(detail: dict) -> str | None:
    """When a phone says the thing happened (``detail.at``, epoch ms: a call,
    a text), as UTC ISO-8601. A call collected hours later used to be stamped
    with its upload time, which put it on the wrong day in the recap. Only a
    time within the last 60 days and not in the future is believed."""
    raw = detail.get("at")
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    now = datetime.now(UTC)
    try:
        when = datetime.fromtimestamp(raw / 1000, UTC)
    except (OverflowError, OSError, ValueError):
        return None
    if when > now + timedelta(minutes=5) or when < now - timedelta(days=60):
        return None
    return when.isoformat()

def _client() -> aiohttp.ClientSession:
    global _http
    if _http is None or _http.closed:
        _http = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=60.0))
    return _http


def _redis() -> redis.Redis:
    return redis.from_url(REDIS_URL, decode_responses=True)


def _retry_delay(attempts: int) -> int:
    return int(min(RETRY_BASE_SECONDS * (2 ** max(0, attempts - 1)), RETRY_MAX_SECONDS))


# Scheduler

async def scheduler_loop() -> None:
    """Queue scheduled jobs whose next run time has arrived."""
    rc = _redis()
    while True:
        try:
            now = datetime.now(UTC)
            for job in await _all_jobs(rc):
                if not job.get("enabled"):
                    continue
                nxt = job.get("next_run_at")
                if not nxt:
                    continue
                try:
                    due_at = datetime.fromisoformat(nxt)
                except ValueError:
                    continue
                if due_at.tzinfo is None:
                    due_at = due_at.replace(tzinfo=UTC)
                if now >= due_at:
                    await store.enqueue(rc, job["id"])
                    # Move the anchor forward so the job is not re-queued every
                    # tick while its run is still pending.
                    job["next_run_at"] = next_run_at(
                        job["period"], job["run_at"], job.get("timezone")
                    ).isoformat()
                    await store.save_job(rc, job)
                    log.info(
                        "Queued scheduled %s/%s report for %s",
                        job.get("type"), job.get("period"), job.get("user"),
                    )
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.error("Scheduler tick failed: %s", e)
        await asyncio.sleep(SCHEDULER_TICK_SECONDS)


async def _all_jobs(rc) -> list[dict[str, Any]]:
    jobs: list[dict[str, Any]] = []
    async for key in rc.scan_iter(match=f"{store.JOB_PREFIX}*", count=200):
        raw = await rc.get(key)
        if raw:
            with contextlib.suppress(json.JSONDecodeError):
                jobs.append(json.loads(raw))
    return jobs


# Worker

async def deliver_notice(body: dict[str, Any]) -> dict[str, Any]:
    """One notice to one user, or to every admin with ``"user": "@admins"``
    (docs/PUSH.md, services/telemetry/notices.py): preference check, ``once``
    dedupe, the in-app outbox, then web push and ntfy, best effort. Report
    notices use it too, so every notice takes the same path."""
    try:
        fields = notices.parse(body)
    except notices.NoticeError as e:
        raise HTTPException(status_code=422, detail=str(e)) from None
    rc = _redis()
    # A parents-only notice (updates, system and ops) is never delivered to a
    # minor. Roles live in identity alone: an unreadable list refuses the
    # notice (503) rather than risk one reaching a child.
    parents_only = fields["audience"] == notices.AUDIENCE_PARENTS
    minors: set[str] = set()
    if parents_only:
        try:
            minors = await notices.minors(_client())
        except Exception as e:
            raise HTTPException(status_code=503, detail=f"Could not resolve the household roles: {e}") from None
    # System notices (outages, the network, errors, deploys, disks) reach admins
    # only, whoever a sender addressed them to.
    system = fields["category"] == notices.ADMIN_CATEGORY
    if fields["user"] != notices.ADMINS and not system:
        if parents_only and fields["user"].lower() in minors:
            return {"status": "SUCCESS", "dropped": "audience"}
        return {"status": "SUCCESS", **await notices.deliver(rc, _client(), fields["user"], fields)}
    try:
        names = await notices.admins(_client())
    except Exception as e:
        raise HTTPException(status_code=503, detail=f"Could not resolve the admins: {e}") from None
    if fields["user"] != notices.ADMINS:
        if fields["user"].lower() not in names:
            log.warning("Dropped a system notice (%s) addressed to a non-admin", fields.get("tag"))
            return {"status": "SUCCESS", "dropped": "not_admin"}
        names = [fields["user"].lower()]
    recipients: dict[str, Any] = {}
    for name in names:
        if parents_only and name in minors:
            recipients[name] = {"dropped": "audience"}
        else:
            recipients[name] = await notices.deliver(rc, _client(), name, fields)
    return {"status": "SUCCESS", "recipients": recipients}


def _report_notice(job: dict[str, Any], kind: str, title: str, body: str, data: dict[str, Any]) -> dict[str, Any]:
    return {
        "user": job["user"],
        "category": "reports",
        "kind": kind,
        "title": title,
        "body": body,
        "tag": f"report:{job.get('type')}:{job.get('period')}",
        # Settings, at the report itself (a failed one: the reports panel).
        "data": {"link": notice_links.link("settings", focus=f"report-{data['report_id']}" if data.get("report_id")
                                           else "section-reports"),
                 "report_type": job.get("type"), "period": job.get("period"), **data},
    }


async def _notify(rc, job: dict[str, Any], report: dict[str, Any]) -> None:
    title = f"Your {report.get('period')} {report.get('type')} report is ready"
    await deliver_notice(_report_notice(
        job, "report_ready", title, (report.get("analysis") or "")[:180],
        {"report_id": report.get("id"), "status": report.get("status")},
    ))


async def _handle_failure(rc, job: dict[str, Any], error: str) -> None:
    attempts = int(job.get("attempts") or 0) + 1
    job["attempts"] = attempts
    job["last_error"] = error[:500]
    job["last_status"] = "error"
    delay = _retry_delay(attempts)
    if attempts >= min(int(job.get("max_attempts") or MAX_ATTEMPTS), MAX_ATTEMPTS):
        job["last_status"] = "failed"
        job["enabled"] = False
        job["failed_at"] = utcnow_iso()
        await store.save_job(rc, job)
        failure_title = f"Your {job.get('period')} {job.get('type')} report could not be generated"
        await deliver_notice(_report_notice(job, "report_failed", failure_title, error[:180], {"error": error[:200]}))
        log.error("Job %s failed permanently after %s attempts: %s", job["id"], attempts, error)
        return
    await store.save_job(rc, job)
    await store.enqueue(rc, job["id"], available_at=time.time() + delay)
    log.warning(
        "Job %s failed (%s); retry %s in %ss", job["id"], error, attempts, delay
    )


async def process_job(job_id: str) -> str:
    """Run one queued job. Returns the outcome for tests/observability."""
    rc = _redis()
    job = await store.get_job(rc, job_id)
    if not job:
        return "missing"

    if not await store.acquire_lock(rc, job_id, JOB_LOCK_TTL_SECONDS):
        return "locked"

    try:
        # 1. Never disturb work Alpaca is already doing: defer instead of
        #    competing, and do not spend an attempt on a busy machine.
        busy, reason = await is_busy()
        if busy:
            await store.enqueue(rc, job_id, available_at=time.time() + BUSY_DEFER_SECONDS)
            job["last_status"] = "deferred_busy"
            job["last_error"] = f"alpaca busy: {reason}"
            await store.save_job(rc, job)
            log.info("Job %s deferred, alpaca busy (%s)", job_id, reason)
            return "deferred"

        # 2. Generate. Transient AI busy/outage errors defer without burning an
        #    attempt or disabling the job; permanent errors retry with backoff.
        try:
            report = await generate_report(
                _client(), job["user"], job["type"], job["period"], job.get("timezone")
            )
        except Exception as e:
            if llm.is_transient_capacity_error(e):
                await store.enqueue(rc, job_id, available_at=time.time() + BUSY_DEFER_SECONDS)
                job["last_status"] = "deferred_busy"
                job["last_error"] = f"model unavailable: {type(e).__name__}: {e}"[:500]
                await store.save_job(rc, job)
                log.info("Job %s deferred, local AI busy/unavailable (%s: %s)", job_id, type(e).__name__, e)
                return "deferred"
            await _handle_failure(rc, job, f"{type(e).__name__}: {e}")
            return "error"

        await store.save_report(rc, report)
        job["attempts"] = 0
        job["last_error"] = None
        job["last_status"] = report.get("status")
        job["last_run_at"] = utcnow_iso()
        if job.get("enabled") and job.get("period"):
            job["next_run_at"] = next_run_at(
                job["period"], job["run_at"], job.get("timezone")
            ).isoformat()
        await store.save_job(rc, job)
        if report.get("status") == "ready":
            await _notify(rc, job, report)
        return report.get("status", "ready")
    finally:
        await store.release_lock(rc, job_id)


async def worker_loop() -> None:
    rc = _redis()
    while True:
        try:
            for job_id in await store.dequeue_due(rc):
                try:
                    await process_job(job_id)
                except asyncio.CancelledError:
                    raise
                except Exception as e:
                    log.error("Worker failed on job %s: %s", job_id, e)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.error("Worker tick failed: %s", e)
        await asyncio.sleep(WORKER_TICK_SECONDS)


# MailCow overview history: collect once an hour, keep 90 days.

async def _mailcow_numbers(client: aiohttp.ClientSession) -> dict[str, Any] | None:
    """Ask the mail service for the current MailCow overview numbers.

    Uses an admin user's id so the mail service's may_manage check passes.
    Returns None when MailCow is not connected or no admin exists.
    """
    try:
        admins = await notices.admins(client)
    except Exception:
        admins = []
    if not admins:
        return None
    user = admins[0]
    headers = {"X-Internal-Secret": INTERNAL_SECRET, "X-User-Id": user}
    try:
        async with client.get(
            f"{MAIL_SVC.rstrip('/')}/mailcow/overview", headers=headers
        ) as resp:
            if resp.status != 200:
                return None
            body = await resp.json(content_type=None)
    except Exception as exc:
        log.warning("MailCow overview unreachable: %s", type(exc).__name__)
        return None
    if not isinstance(body, dict) or not body.get("configured"):
        return None
    parts = body.get("parts") or {}
    mailboxes_part = parts.get("mailboxes", {}) or {}
    mailboxes_data = mailboxes_part.get("data") or {}
    disk_data = (parts.get("disk", {}) or {}).get("data") or {}
    queue_data = (parts.get("queue", {}) or {}).get("data") or {}
    quarantine_data = (parts.get("quarantine", {}) or {}).get("data") or {}

    def _num(value: Any) -> int | None:
        if value is None or value == "":
            return None
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            try:
                return int(value)
            except (TypeError, ValueError):
                return None
        s = str(value).strip().replace(",", "")
        # Accept a leading number (handles "11G", "40G", "28%").
        sign = ""
        if s and s[0] in "+-":
            sign, s = s[0], s[1:]
        digits = ""
        dot = False
        for ch in s:
            if ch.isdigit():
                digits += ch
            elif ch == "." and not dot:
                dot = True
                digits += ch
            elif digits:
                break
        if not digits:
            return None
        try:
            return int(float(sign + digits))
        except (TypeError, ValueError):
            return None

    def _pct(value: Any) -> float | None:
        if value is None or value == "":
            return None
        try:
            v = float(str(value).replace("%", ""))
            return v
        except (TypeError, ValueError):
            return None

    return {
        "at": utcnow_iso(),
        "mailboxes_used": _num(mailboxes_data.get("used_bytes")),
        "mailboxes_total": _num(mailboxes_data.get("total")),
        "mailboxes_active": _num(mailboxes_data.get("active")),
        "queue_waiting": _num(queue_data.get("waiting")),
        "quarantine_held": _num(quarantine_data.get("held")),
        "disk_used_percent": _pct(disk_data.get("used_percent")),
        "disk_used": _num(disk_data.get("used")),
        "disk_total": _num(disk_data.get("total")),
    }


async def mailcow_history_loop() -> None:
    """Once an hour, record the MailCow overview numbers in Redis."""
    client = _client()
    while True:
        try:
            snapshot = await _mailcow_numbers(client)
            if snapshot:
                rc = _redis()
                await save_mailcow_snapshot(rc, snapshot)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.warning("MailCow history collection failed: %s", exc)
        await asyncio.sleep(MAILCOW_HISTORY_INTERVAL_SECONDS)


# HTTP API

def _internal_ok(value: str | None) -> bool:
    expected = INTERNAL_SECRET or ""
    return bool(expected) and secret_matches(value or "", expected)


@asynccontextmanager
async def lifespan(app):
    # Identity's settings over .env, once (homehub_url turns the HomeHub integration on or off).
    from services.config import resolve_runtime_config
    await resolve_runtime_config()
    from services.common import household_tz
    await household_tz.startup("telemetry")
    try:
        if learned := await store.learn_false_alarms(_redis()):
            log.info("remembered %d pictures parents had marked as false alarms", learned)
    except Exception as exc:  # the service starts without them; the next start tries again
        log.warning("earlier false alarms were not read: %s", exc)
    tasks = [
        asyncio.create_task(scheduler_loop()),
        asyncio.create_task(worker_loop()),
        asyncio.create_task(mailcow_history_loop()),
        asyncio.create_task(guardian.recap_loop(_redis, _client, deliver_notice)),
        asyncio.create_task(spotify_sync.sync_loop(_redis, _client, deliver_notice)),
        asyncio.create_task(app_catalog.catalog_loop(_redis, _client, deliver_notice)),
        asyncio.create_task(run_device_tracker(notify=deliver_notice)),
    ]
    log.info("Telemetry scheduler + worker started")
    try:
        yield
    finally:
        for task in tasks:
            task.cancel()
        for task in tasks:
            with contextlib.suppress(asyncio.CancelledError):
                await task
        if _http and not _http.closed:
            await _http.close()


def create_app():
    from fastapi import Body, Depends, FastAPI, Header, HTTPException, Query
    from pydantic import BaseModel

    async def require_internal(x_internal_secret: str | None = Header(None)):
        if not _internal_ok(x_internal_secret):
            raise HTTPException(status_code=401, detail="Invalid internal secret")
        return True

    from services.common.logging_utils import redact_access_log


    redact_access_log()

    application = FastAPI(title="Telemetry Scheduler", lifespan=lifespan)

    @application.get("/health")
    async def health():
        return {"status": "ok", "service": "telemetry"}

    @application.get("/api/telemetry/schedules/{user}")
    async def get_schedules(user: str, _: bool = Depends(require_internal)):
        rc = _redis()
        return {"status": "SUCCESS", "jobs": await store.list_jobs(rc, user)}

    @application.put("/api/telemetry/schedules/{user}")
    async def put_schedule(
        user: str,
        body: dict = Body(...),
        _: bool = Depends(require_internal),
    ):
        report_type = str(body.get("type") or "health")
        period = str(body.get("period") or "daily")
        if report_type not in REPORT_TYPES:
            raise HTTPException(status_code=422, detail=f"type must be one of {list(REPORT_TYPES)}")
        if period not in PERIODS:
            raise HTTPException(status_code=422, detail=f"period must be one of {list(PERIODS)}")
        run_at = str(body.get("run_at") or "21:00")
        # Blank = the household zone at run time (schedule.resolve_timezone).
        tz = str(body.get("timezone") or "")
        enabled = bool(body.get("enabled", True))
        rc = _redis()
        existing = await store.list_jobs(rc, user)
        match = next(
            (j for j in existing if j.get("type") == report_type and j.get("period") == period),
            None,
        )
        job = store.make_job(user, report_type, period, run_at, tz, enabled, job_id=match and match["id"])
        await store.save_job(rc, job)
        return {"status": "SUCCESS", "job": job}

    @application.delete("/api/telemetry/schedules/{user}/{job_id}")
    async def delete_schedule(user: str, job_id: str, _: bool = Depends(require_internal)):
        rc = _redis()
        job = await store.get_job(rc, job_id)
        if not job or job.get("user") != user:
            raise HTTPException(status_code=404, detail="Job not found")
        await store.delete_job(rc, job)
        return {"status": "SUCCESS", "deleted": job_id}

    @application.post("/api/telemetry/reports/request")
    async def request_report(
        body: dict = Body(...),
        _: bool = Depends(require_internal),
    ):
        """Queue an on-demand report. Returns immediately; the queue decides when."""
        user = str(body.get("user") or "")
        if not user:
            raise HTTPException(status_code=422, detail="user is required")
        report_type = str(body.get("type") or "health")
        period = str(body.get("period") or "daily")
        if report_type not in REPORT_TYPES or period not in PERIODS:
            raise HTTPException(status_code=422, detail="invalid type or period")
        rc = _redis()
        job = store.make_job(
            user,
            report_type,
            period,
            str(body.get("run_at") or "21:00"),
            str(body.get("timezone") or ""),
            enabled=False,
        )
        await store.save_job(rc, job)
        await store.enqueue(rc, job["id"])
        return {"status": "QUEUED", "job_id": job["id"]}

    @application.get("/api/telemetry/reports/{user}")
    async def get_reports(
        user: str,
        type: str | None = Query(default=None),
        period: str | None = Query(default=None),
        limit: int = Query(default=20, le=100),
        _: bool = Depends(require_internal),
    ):
        rc = _redis()
        return {
            "status": "SUCCESS",
            "reports": await store.list_reports(rc, user, type, period, limit),
        }

    @application.get("/api/telemetry/reports/{user}/latest")
    async def get_latest(
        user: str,
        type: str = Query(default="health"),
        period: str = Query(default="any"),
        _: bool = Depends(require_internal),
    ):
        rc = _redis()
        report = await store.latest_report(rc, user, type, period)
        return {"status": "SUCCESS", "report": report}

    @application.get("/api/telemetry/notifications/{user}")
    async def get_notifications(
        user: str, limit: int = Query(default=20, le=100), _: bool = Depends(require_internal)
    ):
        rc = _redis()
        return {"status": "SUCCESS", "notifications": await store.list_notifications(rc, user, limit)}

    @application.post("/api/telemetry/activity")
    async def record_activity(body: dict = Body(...), _: bool = Depends(require_internal)):
        """One thing a person did inside Jarvis (music, a game, a page, a verse).

        Callers send what happened; the feed keeps the last few hundred events
        per user and a profile reads them back newest-first. ``at`` defaults to
        now (ISO-8601, UTC)."""
        user = str(body.get("user") or "").strip()
        feature = str(body.get("feature") or "").strip()
        if not user or not feature:
            raise HTTPException(status_code=422, detail="user and feature required")
        detail = body.get("detail") if isinstance(body.get("detail"), dict) else {}
        event = {
            "user": user,
            "feature": feature,
            "item": str(body.get("item") or "").strip(),
            "action": str(body.get("action") or "view").strip(),
            "duration_s": body.get("duration_s"),
            "at": str(body.get("at") or "").strip() or _happened_at(detail) or utcnow_iso(),
            "detail": detail,
        }
        rc = _redis()
        # A child's events are scanned for concerns as they land (never fails the record).
        await guardian.record_activity(rc, _client(), event, deliver_notice)
        return {"status": "SUCCESS", "event": event}

    @application.get("/api/telemetry/recap/{user}")
    async def get_recap(user: str, day: str = Query(default=""), _: bool = Depends(require_internal)):
        """A child's weekly recap for the week holding ``day`` (today by default).

        This week is built now (so far). A finished week is the recap kept on
        the Sunday it was sent, so it reads the same as the notice did even
        after the raw activity has aged out; a finished week never kept is
        built now. ``weeks`` lists every kept week, newest first, so a parent
        can step back through them.
        """
        try:
            today = guardian.household_now().date()
            when = date.fromisoformat(day) if day else today
        except ValueError:
            raise HTTPException(status_code=422, detail="day must be YYYY-MM-DD") from None
        rc = _redis()
        week = guardian.guardian_recap.week_bounds(when)[0]
        current = week == guardian.guardian_recap.week_bounds(today)[0]
        recap = None if current else await store.get_saved_recap(rc, user, week.isoformat())
        saved = recap is not None
        if recap is None:
            recap = await guardian.build_recap(rc, user, when)
        return {
            "status": "SUCCESS",
            "recap": recap,
            "current": current,
            "saved": saved,
            "weeks": await store.saved_recap_weeks(rc, user),
        }

    @application.get("/api/telemetry/concerns/{user}")
    async def get_concerns(user: str, limit: int = Query(default=50, le=300), _: bool = Depends(require_internal)):
        rc = _redis()
        return {"status": "SUCCESS", "concerns": list(reversed(await store.list_concerns(rc, user)))[:limit]}

    @application.get("/api/telemetry/concerns/{user}/{concern_id}/image")
    async def get_concern_image(
        user: str, concern_id: str, _: bool = Depends(require_internal)
    ):
        """The original encoded image for one concern, for an authorized export.

        The bytes are returned as base64 in JSON; they are never written to
        disk here and are never part of the normal concern list.
        """
        rc = _redis()
        for concern in await store.list_concerns(rc, user):
            if str(concern.get("id") or "") == concern_id:
                payload = await store.get_concern_image(rc, user, concern_id)
                if not payload:
                    raise HTTPException(status_code=404, detail="image expired or unavailable")
                return {
                    "status": "SUCCESS",
                    "file_name": concern.get("file_name") or "concern-image.jpg",
                    "image_b64": payload,
                }
        raise HTTPException(status_code=404, detail="concern not found")

    @application.post("/api/telemetry/concerns/{user}/{concern_id}/review")
    async def review_concern(
        user: str,
        concern_id: str,
        body: dict[str, Any],
        _: bool = Depends(require_internal),
    ):
        """Record a parent's or administrator's human review of one concern."""
        verdict = str(body.get("verdict") or "").strip().lower()
        if verdict not in ("confirmed", "dismissed"):
            raise HTTPException(status_code=422, detail="verdict must be confirmed or dismissed")
        by = str(body.get("by") or "").strip()[:80]
        if not by:
            raise HTTPException(status_code=422, detail="by is required")
        concern = await store.review_concern(
            _redis(), user, concern_id, verdict, by, str(body.get("note") or "")
        )
        if not concern:
            raise HTTPException(status_code=404, detail="concern not found")
        return {"status": "SUCCESS", "concern": concern}

    @application.post("/api/telemetry/concerns/{user}/clear")
    async def clear_concerns(user: str, body: dict[str, Any], _: bool = Depends(require_internal)):
        """Remove concerns by id, with their reviews and kept images. The
        gateway decides which ids the asking parent may clear."""
        ids = body.get("ids")
        if not isinstance(ids, list) or not ids or not all(isinstance(i, str) and i for i in ids):
            raise HTTPException(status_code=422, detail="ids must be a non-empty list of concern ids")
        cleared = await store.clear_concerns(_redis(), user, ids)
        return {"status": "SUCCESS", "cleared": cleared}

    @application.post("/api/telemetry/media/scan")
    async def scan_media(
        body: dict[str, Any], _: bool = Depends(require_internal)
    ):
        """Scan a photo or video thumbnail from a child's phone for safety concerns."""
        user = str(body.get("user") or "").strip().lower()
        if not user:
            raise HTTPException(status_code=422, detail="user is required")
        file_name = str(body.get("file_name") or "media.jpg").strip()
        media_type = str(body.get("media_type") or "image").strip().lower()
        image_b64 = str(body.get("image_b64") or body.get("thumbnail_b64") or "").strip()
        metadata = body.get("metadata") if isinstance(body.get("metadata"), dict) else {}
        if not image_b64:
            raise HTTPException(status_code=422, detail="image_b64 or thumbnail_b64 is required")

        rc = _redis()
        client = _client()
        child = (await guardian.children(client)).get(user)
        if not child:
            return {"status": "SUCCESS", "scanned": False, "reason": "not_a_monitored_child"}

        if media_type == guardian.VIDEO_CALL or metadata.get("feature") == guardian.VIDEO_CALL:
            # A screenshot from a video call: kept like a photo concern, but a
            # parent hears only once two checks agree on enough frames.
            found = await guardian.scan_video_call_frame(
                rc, client, child, file_name, image_b64, metadata, deliver_notice
            )
            if not found:
                return {"status": "SUCCESS", "concern": False}
            return {
                "status": "SUCCESS",
                "concern": True,
                "category": found["category"],
                "level": found["level"],
                "label": found["label"],
                "has_image": bool(found.get("has_image")),
                "alert": (found.get("alert") or {}).get("state"),
            }

        if await store.known_false_alarm(rc, user, child.get("parents") or [], image_b64):
            return {"status": "SUCCESS", "concern": False, "known_false_alarm": True}

        try:
            concern = await guardian.scan_media_item(
                client, child, media_type, file_name, image_b64, metadata
            )
        except guardian.MediaScanUnavailable as exc:
            # Not checked is not clean: 503 keeps the phone's place so it sends
            # this picture again later instead of marking it done. Retry-After
            # tells it when, so a GPU box that is off is not met with a retry storm;
            # the detail is plain (the reason is in the log, once).
            offline = llm.LOCAL_MODEL.is_down()
            retry_after = MEDIA_SCAN_RETRY_OFFLINE_S if offline else MEDIA_SCAN_RETRY_S
            log.info("media scan for %s deferred (%s); retry in %ss", user, exc, retry_after)
            return JSONResponse(
                status_code=503,
                headers={"Retry-After": str(retry_after)},
                content={"detail": "The photo check is not available right now; keep the picture and try again later.",
                         "scanned": False, "retry_after_s": retry_after, "offline": "local_model" if offline else None},
            )
        if concern:
            if await store.save_concern_image(rc, user, str(concern.get("id") or ""), image_b64):
                concern["has_image"] = True
                concern["image_kept_days"] = store.CONCERN_IMAGE_TTL_SECONDS // 86400
            await store.add_concerns(rc, user, [concern])
            day = guardian.household_now().date().isoformat()
            monitor = guardian.concern_monitor
            for parent in child.get("parents") or []:
                # Each parent chose how serious a concern must be to hear now.
                if not monitor.pages_parent(concern, monitor.parent_level(child, parent)):
                    continue
                try:
                    await deliver_notice(guardian._concern_notice(parent, child, concern, day))
                except Exception as exc:
                    log.warning("concern notice to %s failed: %s", parent, exc)
            return {
                "status": "SUCCESS",
                "concern": True,
                "category": concern["category"],
                "level": concern["level"],
                "label": concern["label"],
                "has_image": bool(concern.get("has_image")),
            }
        return {"status": "SUCCESS", "concern": False}

    @application.post("/api/telemetry/audio/scan")
    async def scan_audio(
        body: dict[str, Any], _: bool = Depends(require_internal)
    ):
        """Transcribe one recorded voice message and scan what it says.

        The audio is the point: a child who is sent a threat by voice, or who
        records one, says nothing the phrase list can read. The clip is handed
        to the household's own Whisper on this LAN and never stored - not on
        disk, not in Redis - and only the transcript is kept, as a text message
        in the child's feed, where everything that scans texts already looks.
        """
        user = str(body.get("user") or "").strip().lower()
        if not user:
            raise HTTPException(status_code=422, detail="user is required")
        audio_b64 = str(body.get("audio_b64") or "").strip()
        if not audio_b64:
            raise HTTPException(status_code=422, detail="audio_b64 is required")
        mime_type = str(body.get("mime_type") or "audio/mp4").strip().lower()
        file_name = str(body.get("file_name") or "voice-note.m4a").strip()
        metadata = body.get("metadata") if isinstance(body.get("metadata"), dict) else {}
        try:
            audio = base64.b64decode(audio_b64, validate=True)
        except (binascii.Error, ValueError):
            raise HTTPException(status_code=422, detail="audio_b64 is not base64 audio") from None
        if not audio:
            raise HTTPException(status_code=422, detail="audio_b64 is empty")
        if len(audio) > guardian.MAX_AUDIO_BYTES:
            raise HTTPException(status_code=422, detail="that clip is too large to be a voice message")

        rc = _redis()
        client = _client()
        child = (await guardian.children(client)).get(user)
        if not child or child.get("monitoring") == "off":
            # Adults, and children whose parents turned monitoring off, never
            # have their voice notes read.
            return {"status": "SUCCESS", "scanned": False, "reason": "not_a_monitored_child"}

        # A notification retried by the outbox, or an MMS part re-read, is the
        # same clip: transcribe it once.
        message_key = str(metadata.get("message_key") or "").strip()
        seen_key = f"tel:audio_seen:{user}:{message_key}" if message_key else ""
        if seen_key and not await rc.set(seen_key, "1", nx=True, ex=AUDIO_SEEN_SECONDS):
            return {"status": "SUCCESS", "scanned": False, "reason": "already_scanned"}

        try:
            transcript = await guardian.transcribe_audio(client, audio, mime_type, file_name)
        except guardian.AudioScanUnavailable as exc:
            if seen_key:
                # Unseen again, so the retry is not turned away as a duplicate.
                await rc.delete(seen_key)
            offline = llm.LOCAL_MODEL.is_down()
            retry_after = MEDIA_SCAN_RETRY_OFFLINE_S if offline else AUDIO_SCAN_RETRY_S
            log.info("audio scan for %s deferred (%s); retry in %ss", user, exc, retry_after)
            return JSONResponse(
                status_code=503,
                headers={"Retry-After": str(retry_after)},
                content={"detail": "The voice message could not be read right now; keep it and try again later.",
                         "scanned": False, "retry_after_s": retry_after, "offline": "transcriber" if offline else None},
            )

        if transcript.strip().lower() in guardian.NO_SPEECH:
            return {"status": "SUCCESS", "scanned": True, "transcript": "", "concern": False}

        event = guardian.voice_message_event(user, transcript, mime_type, file_name, metadata)
        found = await guardian.record_activity(rc, client, event, deliver_notice)
        top = max(found, key=lambda c: guardian.concern_monitor.LEVELS.index(c["level"])) if found else None
        return {
            "status": "SUCCESS",
            "scanned": True,
            "transcript": transcript,
            "concern": bool(top),
            **(
                {"category": top["category"], "level": top["level"], "label": top["label"]}
                if top else {}
            ),
        }

    @application.get("/api/telemetry/comms/{user}")
    async def get_comms(
        user: str, days: int = Query(default=7, ge=1, le=60), _: bool = Depends(require_internal)
    ):
        """One person's calls, texts and message notifications over the last
        ``days``, newest first (the parents' Calls & messages tab). The whole
        log is read: a busy texter fills a day with more than the activity
        feed's 200."""
        rc = _redis()
        since = datetime.now(UTC) - timedelta(days=days)
        out = []
        for e in await store.list_activity(rc, user, store.ACTIVITY_MAX):  # newest first
            if e.get("feature") not in ("calls", "sms", "social"):
                continue
            try:
                when = datetime.fromisoformat(str(e.get("at")))
            except ValueError:
                continue
            if when.tzinfo is None:
                when = when.replace(tzinfo=UTC)
            if when < since:
                continue
            out.append(e)
            if len(out) >= COMMS_MAX:
                break
        return {"status": "SUCCESS", "days": days, "events": out}

    @application.get("/api/telemetry/activity/{user}")
    async def get_activity(
        user: str,
        limit: int = Query(default=50, ge=1, le=ACTIVITY_WINDOW_MAX),
        since: str | None = None,
        until: str | None = None,
        _: bool = Depends(require_internal),
    ):
        """The newest events, or with ``since``/``until`` the events in that
        window (newest first). A busy texter records ~200 things a day, so the
        timeline's earlier days were past the newest 200 and showed nothing."""
        rc = _redis()
        if since is None and until is None:
            return {"status": "SUCCESS", "events": await store.list_activity(rc, user, min(limit, 200))}
        start, end = _window(since, until)
        out = [e for e in await store.list_activity(rc, user, store.ACTIVITY_MAX) if _in_window(e, start, end)]
        return {"status": "SUCCESS", "events": out[:limit], "truncated": len(out) > limit}

    @application.get("/api/telemetry/activity/{user}/counts")
    async def get_activity_counts(
        user: str, since: str, until: str | None = None, _: bool = Depends(require_internal)
    ):
        """How many events of each feature in a window, over the whole record."""
        rc = _redis()
        start, end = _window(since, until)
        counts: dict[str, int] = {}
        for e in await store.list_activity(rc, user, store.ACTIVITY_MAX):
            if _in_window(e, start, end):
                feature = str(e.get("feature") or "other")
                counts[feature] = counts.get(feature, 0) + 1
        return {"status": "SUCCESS", "counts": counts}

    @application.get("/api/telemetry/use/{user}")
    async def get_use(
        user: str, days: int = Query(default=7, ge=1, le=90), _: bool = Depends(require_internal)
    ):
        """What one person does most inside Jarvis (Phase 10), from their own feed.

        Only the derived summary leaves here - the top in-app features and a
        count - never the raw events, so a member sees their own picture while
        the stream behind it stays the parents'."""
        rc = _redis()
        events = await store.list_activity(rc, user, store.ACTIVITY_MAX)
        return {"status": "SUCCESS", "use": jarvis_use.summarize(events, days=days)}

    @application.post("/api/telemetry/usage")
    async def record_usage(body: dict = Body(...), _: bool = Depends(require_internal)):
        """One device's day of screen time and when the day started and stopped
        (the person's day adds up all of their devices)."""
        user = str(body.get("user") or "").strip()
        day = str(body.get("day") or "").strip()
        if not user or not day:
            raise HTTPException(status_code=422, detail="user and day required")
        try:
            millis = int(body.get("millis") or 0)
            sessions = int(body.get("sessions") or 0)
        except (TypeError, ValueError):
            raise HTTPException(status_code=422, detail="millis and sessions must be numbers") from None
        if millis < 0 or sessions < 0:
            raise HTTPException(status_code=422, detail="millis and sessions must not be negative")
        entry = {
            "day": day,
            "millis": millis,
            "first_use": body.get("first_use"),
            "last_use": body.get("last_use"),
            "sessions": sessions,
            "apps": body.get("apps") if isinstance(body.get("apps"), list) else [],
            "source": (str(body.get("source") or "phone").strip() or "phone"),
            "device": str(body.get("device") or "").strip()[:128],
            "at": utcnow_iso(),
        }
        rc = _redis()
        merged = await store.merge_usage(rc, user, entry)
        await collector_health.note_arrival(rc, user, collector_health.USAGE_KIND)
        return {"status": "SUCCESS", "usage": merged}

    @application.post("/api/telemetry/device_health")
    async def record_device_health(body: dict = Body(...), _: bool = Depends(require_internal)):
        """A phone's own word on whether it is still collecting (the gateway
        names the signed-in person): permissions, scheduled workers and each
        collector's last run. Only the allow-listed states are kept."""
        user = str(body.get("user") or "").strip().lower()
        if not user:
            raise HTTPException(status_code=422, detail="user required")
        try:
            report = collector_health.clean_report(body)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        rc = _redis()
        stored = await collector_health.save_report(rc, user, report)
        answer: dict = {"status": "SUCCESS", "device": stored}
        rewind = await collector_health.get_comms_rewind(rc, user)
        if rewind:
            answer["comms_rewind"] = rewind
        return answer

    @application.post("/api/telemetry/comms_rewind")
    async def request_comms_rewind(body: dict = Body(...), _: bool = Depends(require_internal)):
        """Ask people's phones to re-read calls and texts from ``since``
        (ISO-8601 with a zone): after an outage that phones were told had
        succeeded. ``users`` lists usernames. Each phone applies a request once,
        on its next health report; duplicates are dropped as they arrive."""
        users = body.get("users")
        if not isinstance(users, list) or not users or not all(isinstance(u, str) and u.strip() for u in users):
            raise HTTPException(status_code=422, detail="users must be a list of usernames")
        try:
            since = datetime.fromisoformat(str(body.get("since") or ""))
        except ValueError:
            raise HTTPException(status_code=422, detail="since must be an ISO-8601 time") from None
        rc = _redis()
        requests = {}
        for user in users:
            try:
                requests[user.strip().lower()] = await collector_health.set_comms_rewind(rc, user.strip().lower(), since)
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from None
        return {"status": "SUCCESS", "requests": requests}

    @application.get("/api/telemetry/device_health/{user}")
    async def get_device_health(user: str, _: bool = Depends(require_internal)):
        """Every device's latest health report with what is wrong on it, and
        the server's own staleness check (works for phones too old to report)."""
        rc = _redis()
        user = user.strip().lower()
        devices = []
        for report in await collector_health.list_reports(rc, user):
            devices.append({**report, "problems": collector_health.problems(report)})
        seen = collector_health.last_seen(
            await rc.hgetall(f"{collector_health.ARRIVALS_PREFIX}{user}"),
            await store.list_activity(rc, user, store.ACTIVITY_MAX),
            await store.get_usage(rc, user, 7),
        )
        return {"status": "SUCCESS", "user": user, "devices": devices,
                "staleness": collector_health.staleness(seen)}

    @application.get("/api/telemetry/usage/{user}")
    async def get_usage_days(
        user: str, days: int = Query(default=7, le=60), _: bool = Depends(require_internal)
    ):
        rc = _redis()
        return {"status": "SUCCESS", "days": await store.get_usage(rc, user, days)}

    @application.post("/api/telemetry/night")
    async def record_night(body: dict = Body(...), _: bool = Depends(require_internal)):
        """One device's screen-on stretches overnight (the sleep estimate reads them)."""
        device = str(body.get("device") or "").strip()
        night = str(body.get("night") or "").strip()
        user = str(body.get("user") or "").strip()
        if not device or not night or not user or not isinstance(body.get("intervals"), list):
            raise HTTPException(status_code=422, detail="device, night, user and intervals required")
        rc = _redis()
        return {"status": "SUCCESS", "night": await store.merge_night(rc, device, night, body["intervals"], user)}

    @application.get("/api/telemetry/night")
    async def get_night(
        night: str, devices: str = Query(default=""), _: bool = Depends(require_internal)
    ):
        keys = [d.strip() for d in devices.split(",") if d.strip()][:20]
        rc = _redis()
        return {"status": "SUCCESS", "nights": await store.get_nights(rc, keys, night)}

    @application.post("/api/telemetry/apps/inventory")
    async def record_app_inventory(body: dict = Body(...), _: bool = Depends(require_internal)):
        """One child's device's installed apps (the gateway checked the device
        and that it is a minor's). The device's previous list is replaced;
        packages not yet looked up are queued, and apps already known are
        assessed now so a parent hears about a flagged one without waiting."""
        user = str(body.get("user") or "").strip().lower()
        device = str(body.get("device") or "").strip()
        if not user or not device or not isinstance(body.get("apps"), list):
            raise HTTPException(status_code=422, detail="user, device and apps required")
        rc = _redis()
        kept = await app_catalog.save_inventory(rc, user, device, body)
        child = (await guardian.children(_client())).get(user)
        if child:
            try:
                kept["notified"] = await app_catalog.notify_child(rc, child, deliver_notice)
            except Exception as exc:  # a notice that fails never loses the inventory
                log.warning("app notices for %s failed: %s", user, exc)
        return {"status": "SUCCESS", **kept}

    @application.post("/api/telemetry/apps/catalog")
    async def app_catalog_entries(body: dict = Body(...), _: bool = Depends(require_internal)):
        """What is known about some packages (listing summary and review), with
        the unknown or old ones queued ahead of the rest. ``waiting`` names a
        request whose notice is sent again once its verdict is in."""
        packages = body.get("packages")
        if not isinstance(packages, list) or not all(isinstance(p, str) for p in packages):
            raise HTTPException(status_code=422, detail="packages must be a list of package names")
        packages = [p for p in packages if app_catalog.app_vetting.is_package(p)][:100]
        rc = _redis()
        queued = await app_catalog.queue_lookups(rc, packages, first=True)
        waiting = body.get("waiting")
        known = await app_catalog.catalog(rc, packages)
        if isinstance(waiting, dict) and len(packages) == 1 and waiting.get("child") \
                and not app_catalog.settled(known.get(packages[0]) or {}):
            await app_catalog.wait_for(rc, packages[0], {
                "child": str(waiting["child"]).lower(),
                "request_id": waiting.get("request_id"),
                "label": str(waiting.get("label") or "")[:120],
            })
        return {"status": "SUCCESS", "catalog": known, "queued": queued}

    @application.get("/api/telemetry/apps/{user}")
    async def app_inventory(user: str, _: bool = Depends(require_internal)):
        """A child's apps across their devices, each with what is known about
        it; the gateway adds the policy and decides who may see it."""
        rc = _redis()
        user = user.strip().lower()
        apps, devices = await app_catalog.merged_apps(rc, user)
        backoff = await app_catalog.backoff_state(rc)
        return {
            "status": "SUCCESS",
            "devices": devices,
            "apps": apps,
            "catalog": await app_catalog.catalog(rc, [a["package"] for a in apps]),
            "lookups": {
                "enabled": app_catalog.APP_CATALOG_ENABLED,
                "paused_until": (backoff or {}).get("until_iso"),
                "paused_reason": (backoff or {}).get("reason"),
                **await app_catalog.checks_state(rc, user),
            },
        }

    @application.post("/api/telemetry/notify")
    async def notify(body: dict = Body(...), _: bool = Depends(require_internal)):
        """Send one notification to a user from another service (docs/PUSH.md)."""
        return await deliver_notice(body)

    @application.post("/api/telemetry/events")
    async def list_events(body: dict = Body(...), _: bool = Depends(require_internal)):
        """Query the Jarvis event journal for the caller (docs/PUSH.md, Event journal).

        Body: ``{user, kind, since, until, person, game, q, category, failed_only,
        limit}``. The viewer always sees family events plus their own personal
        ones; a parent also sees parents events, and an admin also sees admin
        events. Roles come from identity (the server-side user context), never
        from the body. Private Chat and Beloved are never stored, so they are
        never returned.
        """
        viewer = str(body.get("user") or "").strip()
        if not viewer:
            raise HTTPException(status_code=422, detail="user is required")
        try:
            limit = int(body.get("limit") or 50)
        except (TypeError, ValueError):
            limit = 50
        limit = max(1, min(limit, 100))
        client = _client()
        try:
            admins = {str(n).strip().lower() for n in await notices.admins(client)}
        except Exception:
            admins = set()
        try:
            role = await notices.family_role(client, viewer)
        except Exception:
            role = "other"
        rc = _redis()
        return {
            "status": "SUCCESS",
            "events": await store.list_events(
                rc, viewer,
                is_admin=viewer.lower() in admins,
                is_parent=role in {"father", "mother"},
                kind=body.get("kind"),
                since=body.get("since"),
                until=body.get("until"),
                person=body.get("person"),
                game=body.get("game"),
                q=body.get("q"),
                category=body.get("category"),
                failed_only=bool(body.get("failed_only")),
                limit=limit,
            ),
        }

    @application.get("/api/telemetry/push/key")
    async def get_push_key(_: bool = Depends(require_internal)):
        """VAPID public key the browser needs to subscribe."""
        return {"status": "SUCCESS", "public_key": await push.vapid_public_key()}

    @application.post("/api/telemetry/push/subscribe")
    async def subscribe_push(body: dict = Body(...), _: bool = Depends(require_internal)):
        user = str(body.get("user") or "")
        subscription = body.get("subscription")
        if not user or not isinstance(subscription, dict) or not subscription.get("endpoint"):
            raise HTTPException(status_code=422, detail="user and subscription.endpoint required")
        await push.save_subscription(user, subscription)
        return {"status": "SUCCESS"}

    @application.post("/api/telemetry/push/unsubscribe")
    async def unsubscribe_push(body: dict = Body(...), _: bool = Depends(require_internal)):
        user = str(body.get("user") or "")
        endpoint = str(body.get("endpoint") or "")
        if not user or not endpoint:
            raise HTTPException(status_code=422, detail="user and endpoint required")
        removed = await push.remove_subscription(user, endpoint)
        return {"status": "SUCCESS", "removed": removed}

    # --- Deleting a person, and finding keys they left behind ----------------

    class OrphanRequest(BaseModel):
        usernames: list[str] = []
        clean: bool = False

    #: ``<prefix><username>`` or ``<prefix><username>:...``; the first
    #: key segment after the prefix is the person.
    _USER_PREFIXES = (
        "tel:jobs:user:", "tel:reports:user:", "tel:notify:", "tel:activity:",
        "tel:usage:", "tel:usagedev:", "tel:concerns:", "tel:concern-reviews:",
        "tel:concern-image:", "tel:recap:", "tel:devhealth:", "tel:arrivals:",
        "tel:push:sub:", "tel:push:fcm_token:", "tel:apps:devices:",
        "tel:apps:inv:", "tel:apps:notified:", "tel:apps:mb-state:",
        "tel:latest:", "telemetry:notify_once:", "tel:audio_seen:",
        "tel:blocked_site_count:", "tel:blocked_site_sent:", "tel:video_call:frames:",
        "tel:video_call:told:", "tel:recap_sent:", "app_updates:reminded:",
        "tel:journal:", "email:settings:", "email:template:",
    )

    def _username_from_key(key: str) -> str | None:
        for prefix in sorted(_USER_PREFIXES, key=len, reverse=True):
            if key.startswith(prefix):
                return key[len(prefix):].split(":", 1)[0] or None
        return None

    async def _purge_user(r, username: str) -> dict[str, int]:
        name = (username or "").strip().lower()
        counts: dict[str, int] = {}
        if not name:
            return counts

        async def delete(keys: list[str]) -> None:
            keys = sorted({key for key in keys if key})
            if keys:
                counts["keys"] = counts.get("keys", 0) + int(await r.delete(*keys) or 0)

        pending: list[str] = []
        for prefix in _USER_PREFIXES:
            pending.append(f"{prefix}{name}")
            async for key in r.scan_iter(match=f"{prefix}{name}:*", count=500):
                pending.append(key)
        await delete(pending)

        # Jobs and reports also have their own record keys and queue entries.
        job_ids = await r.smembers(f"tel:jobs:user:{name}")
        for job_id in job_ids:
            await delete([f"tel:job:{job_id}", f"tel:lock:{job_id}"])
            await r.zrem("tel:queue", job_id)
        report_ids = await r.zrange(f"tel:reports:user:{name}", 0, -1)
        for report_id in report_ids:
            await delete([f"tel:report:{report_id}"])

        # Reverse indexes and shared sets: remove this person's membership.
        async for key in r.scan_iter(match="tel:push:sub:endpoint:*", count=500):
            value = await r.get(key)
            if value in (name, username):
                await delete([key])
        async for key in r.scan_iter(match="tel:apps:mb-users:*", count=500):
            await r.srem(key, name, username)
        await r.hdel("ha:presence:all", name)

        # Night health rows live under the device, with the person inside.
        async for key in r.scan_iter(match="tel:night:*", count=500):
            rows = await r.hgetall(key)
            stale = []
            for field, raw in rows.items():
                try:
                    if json.loads(raw).get("user") in (name, username):
                        stale.append(field)
                except Exception:
                    continue
            if stale:
                await r.hdel(key, *stale)
                counts["tel:night"] = counts.get("tel:night", 0) + len(stale)

        # Waiting-install rows name the child inside the JSON.
        async for key in r.scan_iter(match="tel:apps:waiting:*", count=500):
            raw = await r.get(key)
            if not raw:
                continue
            try:
                rows = json.loads(raw)
            except Exception:
                continue
            if not isinstance(rows, list):
                continue
            kept = [row for row in rows if not (isinstance(row, dict) and row.get("child") in (name, username))]
            if len(kept) != len(rows):
                counts["tel:apps:waiting"] = counts.get("tel:apps:waiting", 0) + (len(rows) - len(kept))
                if kept:
                    await r.set(key, json.dumps(kept))
                else:
                    await delete([key])
        return counts

    async def _orphans(r, known: set[str]) -> dict[str, list[str]]:
        found: dict[str, set[str]] = {}
        for prefix in _USER_PREFIXES:
            async for key in r.scan_iter(match=f"{prefix}*", count=1000):
                name = _username_from_key(key)
                if name and name not in known:
                    found.setdefault(prefix.rstrip(":"), set()).add(name)
        async for key in r.scan_iter(match="tel:push:sub:endpoint:*", count=500):
            value = await r.get(key)
            if value and value not in known:
                found.setdefault("tel:push:sub:endpoint", set()).add(value)
        async for key in r.scan_iter(match="tel:apps:mb-users:*", count=500):
            for value in await r.smembers(key):
                if value and value not in known:
                    found.setdefault("tel:apps:mb-users", set()).add(value)
        async for key in r.scan_iter(match="tel:apps:waiting:*", count=500):
            raw = await r.get(key)
            try:
                rows = json.loads(raw) if raw else []
            except Exception:
                rows = []
            for row in rows if isinstance(rows, list) else []:
                if isinstance(row, dict) and row.get("child") and row["child"] not in known:
                    found.setdefault("tel:apps:waiting", set()).add(row["child"])
        return {key: sorted(values) for key, values in found.items()}

    @application.post("/internal/users/{username}/purge")
    async def internal_purge_user(username: str, _: bool = Depends(require_internal)):
        r = _redis()
        return {"service": "telemetry", "username": username, "removed": await _purge_user(r, username)}

    @application.post("/internal/orphans")
    async def internal_orphans(body: OrphanRequest, _: bool = Depends(require_internal)):
        known = {name.strip().lower() for name in body.usernames if name and name.strip()}
        r = _redis()
        orphans = await _orphans(r, known)
        cleaned = 0
        if body.clean:
            for names in orphans.values():
                for name in names:
                    if name.lower() not in known:
                        await _purge_user(r, name)
                        cleaned += 1
        return {"service": "telemetry", "orphans": orphans, "cleaned": cleaned}

    @application.get("/api/telemetry/mailcow/history")
    async def mailcow_history(
        request: Request,
        period: str = Query(default="day"), _: bool = Depends(require_internal)
    ):
        """MailCow overview numbers for one day, week or 90 days.

        Thinned to at most 200 points. Numbers only: mailboxes used, queue,
        quarantine, disk. Never mail content, addresses or secrets.
        Admin-only: only users with may_manage may view.
        """
        period_days = {"day": 1, "week": 7, "90day": 90}.get(period)
        if period_days is None:
            raise HTTPException(
                status_code=422, detail="period must be one of: day, week, 90day"
            )

        # Admin-only: only users with may_manage may view MailCow history.
        user = request.headers.get("X-User-Id", "")
        if not user:
            raise HTTPException(status_code=401, detail="Authentication required")

        client = _client()
        headers = {"X-Internal-Secret": INTERNAL_SECRET}
        try:
            async with client.get(
                f"{IDENTITY_SVC.rstrip('/')}/internal/mail/mailcow/{urllib.parse.quote(user, safe='')}",
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=10),
            ) as resp:
                if resp.status != 200:
                    raise HTTPException(
                        status_code=503, detail="Could not verify admin status"
                    )
                try:
                    household = await resp.json(content_type=None)
                except Exception:
                    raise HTTPException(
                        status_code=503, detail="Could not verify admin status"
                    ) from None
                if not isinstance(household, dict) or not household.get("may_manage"):
                    raise HTTPException(
                        status_code=403,
                        detail="Only an admin or a parent can view MailCow history",
                    )
        except HTTPException:
            raise
        except Exception:
            log.warning(
                "could not verify MailCow admin status for %s", user
            )
            raise HTTPException(
                status_code=503, detail="Could not verify admin status"
            ) from None

        rc = _redis()
        history = await get_mailcow_history(rc, period_days)
        return {"status": "SUCCESS", "period": period, "points": history}

    return application


app = create_app()


if __name__ == "__main__":
    import os

    import uvicorn

    uvicorn.run(
        app,
        host=os.getenv("TELEMETRY_HOST", "0.0.0.0"),
        port=int(os.getenv("TELEMETRY_PORT", "11438")),
    )
