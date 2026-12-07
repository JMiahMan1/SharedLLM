"""Queue a Beloved study as a background job, at most one per token and day.

The route queues instead of blocking when the household model is unavailable:
the caller gets a queued response and keeps polling for the study, and the
background worker runs the queued job (one per token and day) once the model
is free again.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

log = logging.getLogger("gateway.beloved_study_queue")

#: The custom job type a queued study carries; the worker's dispatch runs it.
JOB_KIND = "beloved_study"
#: How long the (token, day) slot is claimed while the job is pending or running.
SLOT_TTL_SECONDS = 6 * 3600


def slot_key(token: str, day: str) -> str:
    return f"beloved:study:slot:{token}:{day}"


def _redis():
    from services.gateway.cache import get_redis
    return get_redis()


def _slot_key_exists(token: str, day: str) -> bool:
    try:
        return bool(_redis().exists(slot_key(token, day)))
    except Exception as exc:
        log.warning("[beloved-study] slot check failed: %s", exc)
        return False


def _slot_claim(token: str, day: str) -> bool:
    try:
        return bool(_redis().set(slot_key(token, day), "1", nx=True, ex=SLOT_TTL_SECONDS))
    except Exception as exc:
        log.warning("[beloved-study] slot claim failed: %s", exc)
        return False


def _slot_release(token: str, day: str) -> None:
    try:
        _redis().delete(slot_key(token, day))
    except Exception as exc:
        log.warning("[beloved-study] slot release failed: %s", exc)


async def slot_exists(token: str, day: str) -> bool:
    """Whether a study for (token, day) is pending or running."""
    return await asyncio.to_thread(_slot_key_exists, token, day)


async def claim_slot(token: str, day: str) -> bool:
    """Claim the (token, day) slot; False when one is already pending or running."""
    return await asyncio.to_thread(_slot_claim, token, day)


async def release(token: str, day: str) -> None:
    """Give the (token, day) slot back (the job ended)."""
    await asyncio.to_thread(_slot_release, token, day)


async def household_model_down() -> bool:
    """Whether the study needs the local model and it is known to be down."""
    from services.gateway import local_ai
    try:
        from services.gateway.orchestrator import get_all_settings
        settings = await get_all_settings()
        if not local_ai.uses_local_llm(settings):
            return False
    except Exception:
        pass
    try:
        return bool(local_ai.LLM.is_down())
    except Exception:
        return False


def _queued_response(day: str, message: str) -> dict[str, Any]:
    return {"queued": True, "day": day, "message": message}


async def _job_queue():
    from services.gateway.main import get_job_queue
    return await get_job_queue()


async def request(
    token: str,
    day: str,
    *,
    advance: bool = False,
    force: bool = False,
) -> dict[str, Any] | None:
    """Queue the study for (token, day) unless one is already pending or running.

    Returns the queued response, or None when the job queue is unavailable,
    so the caller can fall back to its plain error.
    """
    if await slot_exists(token, day):
        return _queued_response(
            day, "A study for this day is already queued or running."
        )
    if not await claim_slot(token, day):
        return _queued_response(
            day, "A study for this day is already queued or running."
        )
    payload: dict[str, Any] = {
        "job": JOB_KIND,
        "token": token,
        "day": day,
        "advance": bool(advance),
        "force": bool(force),
        # A study needs the model, so it waits while the local AI is down or
        # every model slot is busy, like other background work.
        "background": True,
    }
    try:
        queue = await _job_queue()
        await queue.enqueue_job(token, payload)
    except Exception as exc:
        await release(token, day)
        log.warning("[beloved-study] could not queue the study: %s", exc)
        return None
    log.info("[beloved-study] queued study for %s on %s", token, day)
    return _queued_response(
        day, "The study is queued and waiting for the Librarian model."
    )
