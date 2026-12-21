"""Tell every other service that a person is gone, and keep trying until they agree.

Identity owns the account row; the other services own their own per-user rows
and Redis keys. Deleting an account commits locally first, then calls each
service's ``POST /internal/users/{username}/purge``. A service that is down
must never block or fail the deletion: it is recorded in ``PendingUserPurge``
and a small background loop retries it. The same fan-out powers the admin
orphan sweep.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta

import aiohttp
from sqlmodel import Session, select

from services import config
from services.identity.models import PendingUserPurge

log = logging.getLogger("identity.user_purge")

#: Service name -> config attribute holding its base URL. Email is not a service
#: (it is a library over the shared Redis); Telemetry's purge removes its keys.
SERVICE_CONFIG = {
    "geo": "GEO_SVC_URL",
    "health": "HEALTH_SVC_URL",
    "garden": "GARDEN_SVC_URL",
    "mail": "MAIL_SVC_URL",
    "bible": "BIBLE_SVC_URL",
    "telemetry": "TELEMETRY_SVC_URL",
    "workspace_runtime": "WORKSPACE_RUNTIME_SVC_URL",
    "rag": "RAG_SVC_URL",
    "execution": "EXECUTION_SVC_URL",
    # The gateway keeps the household's wake-word clips (services/gateway/wake_voice.py).
    "gateway": "GATEWAY_INTERNAL_URL",
}

PURGE_TIMEOUT = 3.0
RETRY_INTERVAL = 60.0
MAX_RETRY_DELAY = 3600.0


def service_urls() -> dict[str, str]:
    return {name: str(getattr(config, attr, "") or "").rstrip("/") for name, attr in SERVICE_CONFIG.items()}


def _now() -> datetime:
    return datetime.now(UTC)


async def _post(base: str, path: str, payload: dict, timeout: float) -> dict:
    headers = {"X-Internal-Secret": str(config.INTERNAL_SECRET or "")}
    client_timeout = aiohttp.ClientTimeout(total=timeout)
    async with aiohttp.ClientSession(timeout=client_timeout) as client, client.post(
        f"{base}{path}", json=payload, headers=headers
    ) as resp:
        try:
            body = await resp.json(content_type=None)
        except Exception:
            body = {"detail": await resp.text()}
        if resp.status >= 400:
            raise RuntimeError(f"{resp.status}: {body.get('detail') if isinstance(body, dict) else body}")
        return body if isinstance(body, dict) else {"result": body}


async def _purge_one(service: str, username: str, timeout: float) -> dict:
    base = service_urls().get(service, "")
    if not base:
        raise RuntimeError("service URL is not configured")
    return await _post(base, f"/internal/users/{username}/purge", {}, timeout)


async def purge_services(username: str, *, timeout: float = PURGE_TIMEOUT) -> dict[str, dict]:
    """Call every service in parallel. Never raises; each entry says ok or why not."""
    names = list(SERVICE_CONFIG)
    results = await asyncio.gather(
        *(_purge_one(name, username, timeout) for name in names),
        return_exceptions=True,
    )
    out: dict[str, dict] = {}
    for name, result in zip(names, results, strict=False):
        if isinstance(result, BaseException):
            out[name] = {"ok": False, "error": str(result)}
        else:
            out[name] = {"ok": True, "result": result}
    return out


def record_pending(session: Session, username: str, results: dict[str, dict]) -> None:
    """Store failed services and clear ones that have now confirmed."""
    existing = {
        row.service: row
        for row in session.exec(select(PendingUserPurge).where(PendingUserPurge.username == username)).all()
    }
    for service, result in results.items():
        if result.get("ok"):
            row = existing.get(service)
            if row is not None:
                session.delete(row)
            continue
        row = existing.get(service)
        if row is None:
            row = PendingUserPurge(username=username, service=service, next_attempt_at=_now().isoformat())
            session.add(row)
        row.attempts += 1
        row.last_error = str(result.get("error") or "purge failed")[:500]
        row.next_attempt_at = (_now() + timedelta(seconds=min(MAX_RETRY_DELAY, 30 * (2 ** max(0, row.attempts - 1))))).isoformat()
    session.commit()


async def retry_pending(engine, *, now: datetime | None = None, timeout: float = PURGE_TIMEOUT) -> dict[str, int]:
    """Retry every due pending purge once. Returns attempted/succeeded counts."""
    now = now or _now()
    attempted = succeeded = 0
    with Session(engine) as session:
        due = session.exec(
            select(PendingUserPurge).where(PendingUserPurge.next_attempt_at <= now.isoformat())
        ).all()
        for row in due:
            attempted += 1
            try:
                result = await _purge_one(row.service, row.username, timeout)
            except Exception as exc:
                row.attempts += 1
                row.last_error = str(exc)[:500]
                row.next_attempt_at = (
                    now + timedelta(seconds=min(MAX_RETRY_DELAY, 30 * (2 ** max(0, row.attempts - 1))))
                ).isoformat()
            else:
                succeeded += 1
                log.info(f"[purge] {row.service} confirmed removal of {row.username}: {result}")
                session.delete(row)
            session.commit()
    return {"attempted": attempted, "succeeded": succeeded}


async def run(engine, *, interval: float = RETRY_INTERVAL) -> None:
    """Background loop: keep retrying pending purges until every service answers."""
    while True:
        try:
            await retry_pending(engine)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.warning(f"[purge] retry loop failed: {exc}")
        await asyncio.sleep(interval)


async def service_orphans(
    usernames: list[str], *, clean: bool = False, timeout: float = 10.0
) -> dict[str, dict]:
    """Ask every service which of its rows/keys name a user that no longer exists.

    ``clean=True`` asks each one to delete what it found. A down service is
    reported, never fatal: the sweep is a report an admin reads.
    """
    payload = {"usernames": usernames, "clean": clean}
    names = list(SERVICE_CONFIG)
    results = await asyncio.gather(
        *(_post(base, "/internal/orphans", payload, timeout) if base else None for base in service_urls().values()),
        return_exceptions=True,
    )
    out: dict[str, dict] = {}
    for name, result in zip(names, results, strict=False):
        if result is None:
            out[name] = {"ok": False, "error": "service URL is not configured"}
        elif isinstance(result, BaseException):
            out[name] = {"ok": False, "error": str(result)}
        else:
            out[name] = {"ok": True, **(result if isinstance(result, dict) else {})}
    return out
