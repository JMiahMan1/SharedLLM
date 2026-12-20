"""HTTP API for Curator run artifacts synchronized into Workspaces.

Backed by ``services.gateway.curator_workspace_sync`` (transport + link
registry) and ``services.gateway.curator_workspace_artifacts`` (contract).
Permission model, reusing the gateway's existing rules:

* link / unlink / sync triggers are **admin** operations (matching
  ``delegate_to_curator`` submissions and the Curator Operator routes);
* artifact reads are open to any authenticated user whose workspace listing
  includes the workspace — workspace_runtime enforces owner/admin access on
  every file call made with the caller's user context;
* linked workspaces must be ``privacy="dev"`` and not nextcloud-synced, the
  same gate ``harness_bridge._workspace_curator_check`` applies to Curator
  offloading, so artifacts never land in a private or externally synced tree.

No response ever contains a Curator URL, token, or raw upstream error body:
upstream details are logged server-side and answered with a generic reason.
"""

from __future__ import annotations

import logging
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Query, Request

from services.gateway import workspace_api
from services.gateway.curator_workspace_artifacts import (
    LinksFileError,
    progress_path,
    todo_path,
    validate_job_id,
    validate_workspace_id,
)
from services.gateway.curator_workspace_sync import (
    CuratorUnavailable,
    SyncError,
    add_link,
    fetch_job,
    is_missing_file,
    read_artifacts,
    read_links,
    remove_link,
    sync_link,
    sync_workspace,
)

log = logging.getLogger("gateway.curator_workspace")

router = APIRouter()

#: Generic, safe reasons returned to browsers for upstream failures; the real
#: cause is logged with full detail.
_UNAVAILABLE_DETAIL = "Alpaca Curator is not reachable or not configured in the gateway environment."
_WORKSPACE_UNAVAILABLE_DETAIL = "The workspace service did not answer; try again."


async def _admin(request: Request) -> str:
    from services.gateway.main import _require_admin

    return await _require_admin(request)


async def _user(request: Request) -> str:
    from services.gateway.main import _require_authenticated

    return await _require_authenticated(request)


async def _json_body(request: Request) -> dict[str, Any]:
    try:
        body = await request.json()
    except Exception as exc:
        raise HTTPException(status_code=400, detail="request body must be JSON") from exc
    return body if isinstance(body, dict) else {}


def _audit(event: str, **fields: Any) -> None:
    from services.common import audit as audit_mod

    try:
        audit_mod.audit(
            event,
            user=fields.pop("user", None) or "system",
            origin="gateway",
            service="curator_workspace",
            **fields,
        )
    except Exception:  # pragma: no cover - audit must never raise
        log.debug("audit failed for %s", event, exc_info=True)


async def _workspace_target(user: str, workspace_id: str) -> dict[str, Any]:
    """The workspace as the caller sees it, or 404 (existence never leaks).

    Uses the same ``/workspaces?rag_user=`` listing ``harness_bridge`` uses:
    workspace_runtime filters the list by owner/admin, so a workspace missing
    from the caller's list is simply not found.
    """
    try:
        status, body = await workspace_api.request(
            f"/workspaces?rag_user={quote(user, safe='')}", {}, method="GET"
        )
    except Exception as exc:
        log.warning("[curator-workspace] workspace listing failed: %s", exc)
        raise HTTPException(status_code=502, detail={"error": "workspace_unavailable", "message": _WORKSPACE_UNAVAILABLE_DETAIL}) from exc
    if status >= 400 or not isinstance(body, dict):
        raise HTTPException(status_code=502, detail={"error": "workspace_unavailable", "message": _WORKSPACE_UNAVAILABLE_DETAIL})
    items = body.get("workspaces") or []
    target = next(
        (
            item
            for item in items
            if isinstance(item, dict)
            and (item.get("id") == workspace_id or item.get("display_name") == workspace_id)
        ),
        None,
    )
    if target is None:
        raise HTTPException(status_code=404, detail={"error": "workspace_not_found"})
    return target


def _require_dev_workspace(target: dict[str, Any]) -> None:
    """Curator-linked workspaces must be dev-privacy and not externally synced."""
    if str(target.get("privacy") or "private").lower() != "dev":
        raise HTTPException(
            status_code=400,
            detail={
                "error": "workspace_not_dev",
                "message": "An admin must set workspace privacy to 'dev' before linking Alpaca Curator runs.",
            },
        )
    if str(target.get("sync_mode") or "").lower() == "nextcloud":
        raise HTTPException(
            status_code=400,
            detail={"error": "workspace_nextcloud", "message": "Nextcloud-synced workspaces cannot link Curator runs."},
        )


def _scrub_sync_results(payload: dict[str, Any]) -> dict[str, Any]:
    """Replace upstream error details with generic reasons (they stay in logs)."""
    results = payload.get("results")
    if not isinstance(results, list):
        return payload
    for result in results:
        if not isinstance(result, dict):
            continue
        detail = str(result.get("detail") or "")
        status = str(result.get("status") or "")
        if detail:
            log.warning("[curator-workspace] sync %s: %s", status, detail)
        if status == "curator_unavailable":
            result["detail"] = _UNAVAILABLE_DETAIL
        elif status == "error":
            result["detail"] = "The sync step failed; see gateway logs for detail."
    return payload


def _sync_error_response(exc: Exception) -> HTTPException:
    if isinstance(exc, CuratorUnavailable):
        log.warning("[curator-workspace] curator unavailable: %s", exc)
        return HTTPException(status_code=503, detail={"error": "curator_unavailable", "message": _UNAVAILABLE_DETAIL})
    if isinstance(exc, LinksFileError):
        return HTTPException(status_code=409, detail={"error": "links_file_invalid", "message": str(exc)})
    if isinstance(exc, SyncError):
        return HTTPException(status_code=409, detail={"error": "links_conflict", "message": "links file changed concurrently; retry"})
    if isinstance(exc, workspace_api.WorkspaceError):
        log.warning("[curator-workspace] workspace error: %s", exc)
        return HTTPException(status_code=502, detail={"error": "workspace_unavailable", "message": _WORKSPACE_UNAVAILABLE_DETAIL})
    if isinstance(exc, ValueError):
        return HTTPException(status_code=400, detail=str(exc))
    log.warning("[curator-workspace] unexpected error: %s", exc)
    return HTTPException(status_code=500, detail="internal error")


# --------------------------------------------------------------------------- #
# Link management (admin)
# --------------------------------------------------------------------------- #


@router.post("/api/curator-workspace/links")
async def create_link(request: Request):
    """Link a Curator job to a workspace and run the initial artifact sync."""
    admin = await _admin(request)
    body = await _json_body(request)
    workspace_id = str(body.get("workspace_id") or "").strip()
    job_id = str(body.get("job_id") or "").strip()
    if not workspace_id or not job_id:
        raise HTTPException(status_code=400, detail="workspace_id and job_id are required")
    try:
        workspace_id = validate_workspace_id(workspace_id)
        job_id = validate_job_id(job_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    target = await _workspace_target(admin, workspace_id)
    _require_dev_workspace(target)

    try:
        job = await fetch_job(job_id)
    except Exception as exc:
        raise _sync_error_response(exc) from exc
    if job is None:
        raise HTTPException(status_code=400, detail={"error": "curator_job_not_found"})

    try:
        link_result = await add_link(target.get("id") or workspace_id, job_id, admin)
    except Exception as exc:
        raise _sync_error_response(exc) from exc

    sync_result: dict[str, Any]
    try:
        sync_result = await sync_link(target.get("id") or workspace_id, link_result["link"])
    except Exception as exc:
        log.warning("[curator-workspace] initial sync failed for %s/%s: %s", workspace_id, job_id, exc)
        sync_result = {"status": "curator_unavailable" if isinstance(exc, CuratorUnavailable) else "error", "detail": str(exc)}
    _audit(
        "curator_workspace.link_created" if link_result.get("created") else "curator_workspace.link_exists",
        user=admin,
        workspace_id=workspace_id,
        job_id=job_id,
        sync_status=str(sync_result.get("status") or ""),
    )
    scrubbed = _scrub_sync_results({"results": [sync_result]})["results"][0]
    return {"link": link_result["link"], "created": bool(link_result.get("created")), "sync": scrubbed}


@router.delete("/api/curator-workspace/links")
async def delete_link(request: Request):
    """Unlink a Curator job from a workspace. Artifacts remain in the tree."""
    admin = await _admin(request)
    body = await _json_body(request)
    workspace_id = str(body.get("workspace_id") or "").strip()
    job_id = str(body.get("job_id") or "").strip()
    if not workspace_id or not job_id:
        raise HTTPException(status_code=400, detail="workspace_id and job_id are required")
    try:
        workspace_id = validate_workspace_id(workspace_id)
        job_id = validate_job_id(job_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    try:
        removed = await remove_link(workspace_id, job_id, admin)
    except Exception as exc:
        raise _sync_error_response(exc) from exc
    if not removed:
        raise HTTPException(status_code=404, detail={"error": "link_not_found"})
    _audit("curator_workspace.link_removed", user=admin, workspace_id=workspace_id, job_id=job_id)
    return {
        "removed": True,
        "workspace_id": workspace_id,
        "job_id": job_id,
        "note": "Unlinked; existing curator/run artifacts remain in the workspace and can be deleted with normal file operations.",
    }


@router.get("/api/curator-workspace/links")
async def list_links(request: Request, workspace_id: str = Query(...)):
    """List the jobs linked to one workspace (workspace access required)."""
    user = await _user(request)
    try:
        workspace_id = validate_workspace_id(workspace_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    await _workspace_target(user, workspace_id)
    try:
        links = await read_links(workspace_id, user)
    except Exception as exc:
        raise _sync_error_response(exc) from exc
    return {"workspace_id": workspace_id, "links": links}


# --------------------------------------------------------------------------- #
# Artifact reads (any user with workspace access)
# --------------------------------------------------------------------------- #


@router.get("/api/curator-workspace/artifacts")
async def get_artifacts(
    request: Request,
    workspace_id: str = Query(...),
    job_id: str = Query(...),
):
    """The current artifact view: run.json (parsed) + TODO.md + progress.md."""
    user = await _user(request)
    try:
        workspace_id = validate_workspace_id(workspace_id)
        job_id = validate_job_id(job_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    await _workspace_target(user, workspace_id)
    try:
        artifacts = await read_artifacts(workspace_id, job_id, user=user)
    except Exception as exc:
        raise _sync_error_response(exc) from exc
    if not artifacts.get("run"):
        raise HTTPException(
            status_code=404,
            detail={"error": "artifacts_not_synced", "message": "No synced artifacts yet; trigger a sync or wait for the periodic sweep."},
        )
    return {"workspace_id": workspace_id, "job_id": job_id, "artifacts": artifacts}


@router.get("/api/curator-workspace/todo")
async def get_todo(
    request: Request,
    workspace_id: str = Query(...),
    job_id: str = Query(...),
):
    """One run's TODO.md content (workspace access required)."""
    user = await _user(request)
    try:
        workspace_id = validate_workspace_id(workspace_id)
        job_id = validate_job_id(job_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    await _workspace_target(user, workspace_id)
    try:
        content = await workspace_api.read_file(workspace_id, todo_path(job_id), user=user, max_bytes=250_000)
    except workspace_api.WorkspaceError as exc:
        if is_missing_file(exc):
            raise HTTPException(status_code=404, detail={"error": "artifacts_not_synced"}) from None
        raise _sync_error_response(exc) from exc
    except Exception as exc:
        raise _sync_error_response(exc) from exc
    return {"workspace_id": workspace_id, "job_id": job_id, "content": content}


@router.get("/api/curator-workspace/progress")
async def get_progress(
    request: Request,
    workspace_id: str = Query(...),
    job_id: str = Query(...),
):
    """One run's progress.md content (workspace access required)."""
    user = await _user(request)
    try:
        workspace_id = validate_workspace_id(workspace_id)
        job_id = validate_job_id(job_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    await _workspace_target(user, workspace_id)
    try:
        content = await workspace_api.read_file(workspace_id, progress_path(job_id), user=user, max_bytes=250_000)
    except workspace_api.WorkspaceError as exc:
        if is_missing_file(exc):
            raise HTTPException(status_code=404, detail={"error": "artifacts_not_synced"}) from None
        raise _sync_error_response(exc) from exc
    except Exception as exc:
        raise _sync_error_response(exc) from exc
    return {"workspace_id": workspace_id, "job_id": job_id, "content": content}


# --------------------------------------------------------------------------- #
# Sync trigger (admin)
# --------------------------------------------------------------------------- #


@router.post("/api/curator-workspace/sync")
async def trigger_sync(request: Request):
    """Sync one workspace's links (or a single job) on demand."""
    admin = await _admin(request)
    body = await _json_body(request)
    workspace_id = str(body.get("workspace_id") or "").strip()
    job_id = str(body.get("job_id") or "").strip() or None
    if not workspace_id:
        raise HTTPException(status_code=400, detail="workspace_id is required")
    try:
        workspace_id = validate_workspace_id(workspace_id)
        if job_id:
            job_id = validate_job_id(job_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    await _workspace_target(admin, workspace_id)
    if job_id:
        try:
            links = await read_links(workspace_id, admin)
        except Exception as exc:
            raise _sync_error_response(exc) from exc
        if job_id not in {link["job_id"] for link in links}:
            raise HTTPException(status_code=404, detail={"error": "link_not_found"})
    try:
        payload = await sync_workspace(workspace_id, job_id=job_id, user=admin)
    except Exception as exc:
        raise _sync_error_response(exc) from exc
    _audit(
        "curator_workspace.sync_triggered",
        user=admin,
        workspace_id=workspace_id,
        job_id=job_id or "",
        results=len(payload.get("results") or []),
    )
    return _scrub_sync_results(payload)
