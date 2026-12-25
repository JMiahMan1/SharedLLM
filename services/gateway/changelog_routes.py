"""What each deploy changed (scripts/changelog.py writes it, the What's new page shows it).

``GET /api/changelog?before=<id>&limit=<n>``: deploys, newest first. Everyone in the
family sees what went live; a deploy that failed or was stopped changed nothing for
them, so only an admin sees those and the build numbers.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request

log = logging.getLogger("gateway.changelog")

router = APIRouter()


def _path() -> Path:
    return Path(os.getenv("APP_UPDATES_DIR", "/app/data/app_updates")) / "changelog.json"


def _deploys() -> list[dict[str, Any]]:
    try:
        data = json.loads(_path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    return [entry for entry in data.get("deploys", []) if isinstance(entry, dict)]


@router.get("/api/changelog")
async def changelog(request: Request, before: str = "", limit: int = Query(default=10, ge=1, le=100)) -> dict[str, Any]:
    from services.gateway.main import _acting_identity, _require_authenticated

    await _require_authenticated(request)
    admin = bool((await _acting_identity(request) or {}).get("is_admin"))
    try:
        deploys = await asyncio.to_thread(_deploys)
    except (OSError, ValueError) as exc:
        log.warning("The changelog could not be read: %s", exc)
        raise HTTPException(status_code=503, detail="The list of changes could not be read.") from None
    if not admin:
        deploys = [entry for entry in deploys if entry.get("outcome") == "ok" and entry.get("changes")]
    start = next((i + 1 for i, entry in enumerate(deploys) if entry.get("id") == before), 0) if before else 0
    page = deploys[start:start + limit]
    if not admin:
        page = [
            {**entry, "sha": "", "reason": "", "changes": [{**item, "sha": "", "pr": None} for item in entry["changes"]]}
            for entry in page
        ]
    return {"deploys": page, "more": start + limit < len(deploys)}
