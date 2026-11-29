"""Admin orphan sweep: report (and optionally remove) data whose person is gone.

The registry of what belongs to a person lives in Identity (``user_cleanup``);
Identity also knows every service's purge endpoint. These routes let an
administrator see the dry run first and only then clean, with Identity
enforcing that the caller really is an admin.
"""
from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

router = APIRouter()


async def _identity(request: Request, method: str, path: str) -> JSONResponse:
    from services.gateway.main import _identity_as_caller

    status, body = await _identity_as_caller(request, method, path)
    return JSONResponse(status_code=status, content=body)


@router.get("/api/admin/orphans")
async def admin_orphans(request: Request):
    """Dry run: per service, which rows/keys name a user that no longer exists."""
    return await _identity(request, "GET", "/api/internal/orphans")


@router.post("/api/admin/orphans/clean")
async def admin_orphans_clean(request: Request):
    """Delete what the dry run found, except history tables (audit, revocation)."""
    return await _identity(request, "POST", "/api/internal/orphans/clean")
