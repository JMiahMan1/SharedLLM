"""HTTP API for stealth models (admin only).

Read side: which stealth / free models the providers listed, when each was
first and last seen, whether its free period is still open and which model it
turned out to be. Write side: take one provider's own catalog in, and record a
development use of a model (allowed only for development work).
"""
from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request

from services.gateway import stealth_models

log = logging.getLogger("gateway.stealth_models")

router = APIRouter()


async def _admin(request: Request) -> str:
    from services.gateway.main import _require_admin

    return await _require_admin(request)


async def _json_body(request: Request) -> dict[str, Any]:
    try:
        body = await request.json()
    except Exception as exc:
        raise HTTPException(status_code=400, detail="request body must be JSON") from exc
    return body if isinstance(body, dict) else {}


def _http_error(exc: Exception) -> HTTPException:
    if isinstance(exc, stealth_models.StealthModelRefused):
        return HTTPException(status_code=403, detail=str(exc))
    if isinstance(exc, stealth_models.StealthModelError):
        return HTTPException(status_code=400, detail=str(exc))
    return HTTPException(status_code=500, detail=str(exc))


def _view(record: dict[str, Any], *, now: float | None = None) -> dict[str, Any]:
    """A record as the page reads it, with the open/ended state worked out."""
    view = dict(record)
    view["open"] = stealth_models.is_open(record, now=now)
    return view


@router.get("/api/stealth-models")
async def list_stealth_models(
    request: Request,
    verdict: str = Query(""),
    provider: str = Query(""),
):
    """Every tracked stealth / free model, newest last-seen first."""
    await _admin(request)
    try:
        records = await stealth_models.list_records(verdict=verdict, provider=provider)
    except Exception as exc:
        raise _http_error(exc) from exc
    return {
        "records": [_view(record) for record in records],
        "summary": stealth_models.summary(records),
    }


@router.get("/api/stealth-models/{provider}/{model_id}")
async def get_stealth_model(request: Request, provider: str, model_id: str):
    """One tracked model with its result ledger and identification."""
    await _admin(request)
    record = await stealth_models.get_record(provider, model_id)
    if record is None:
        raise HTTPException(status_code=404, detail="no stealth-model record for that model")
    return {"record": _view(record)}


@router.post("/api/stealth-models/observe")
async def observe_stealth_models(request: Request):
    """Read one provider's own catalog and track what its descriptions say.

    The provider must be one the gateway knows and the household enabled with a
    key; anything else is refused rather than guessed at. Catalog entries are
    also accepted directly (``entries``) for a provider build that has no
    catalog endpoint, in which case ``provider`` is still required.
    """
    await _admin(request)
    body = await _json_body(request)
    provider = str(body.get("provider", "") or "").strip()
    entries = body.get("entries")
    try:
        if entries is not None:
            if not provider:
                raise stealth_models.StealthModelError("provider is required")
            if not isinstance(entries, list):
                raise stealth_models.StealthModelError("entries must be a list")
            records = await stealth_models.observe(
                [entry for entry in entries if isinstance(entry, dict)], provider=provider
            )
            result = {"provider": provider, "seen": len(entries), "tracked": len(records), "records": records}
        else:
            from services.gateway.orchestrator import get_llm_settings

            result = await stealth_models.infer_from_provider(await get_llm_settings(), provider)
    except Exception as exc:
        raise _http_error(exc) from exc
    result["records"] = [_view(record) for record in result.get("records", [])]
    return result


@router.post("/api/stealth-models/{provider}/{model_id}/result")
async def record_stealth_model_result(request: Request, provider: str, model_id: str):
    """Record one development use: ``result`` is tried, worked or failed."""
    await _admin(request)
    body = await _json_body(request)
    try:
        record = await stealth_models.record_result(
            provider,
            model_id,
            work_kind=str(body.get("work_kind", "") or ""),
            result=str(body.get("result", "") or ""),
            job_id=str(body.get("job_id", "") or ""),
            note=str(body.get("note", "") or ""),
        )
    except Exception as exc:
        raise _http_error(exc) from exc
    return {"record": _view(record)}


@router.post("/api/stealth-models/{provider}/{model_id}/identify")
async def identify_stealth_model(request: Request, provider: str, model_id: str):
    """Record which model the code name turned out to be."""
    await _admin(request)
    body = await _json_body(request)
    try:
        record = await stealth_models.identify(
            provider,
            model_id,
            real_model=str(body.get("real_model", "") or ""),
            note=str(body.get("note", "") or ""),
        )
    except Exception as exc:
        raise _http_error(exc) from exc
    return {"record": _view(record)}
