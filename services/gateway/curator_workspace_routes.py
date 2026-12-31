"""HTTP API for Curator run artifacts synchronized into Workspaces.

Backed by ``services.gateway.curator_workspace_sync`` (transport + link
registry) and ``services.gateway.curator_workspace_artifacts`` (contract).
Permission model, reusing the gateway's existing rules:

* link / unlink / sync triggers are **admin** operations (matching
  ``delegate_to_curator`` submissions and the Curator Operator routes);
* artifact reads are open to any authenticated user whose workspace listing
  includes the workspace - workspace_runtime enforces owner/admin access on
  every file call made with the caller's user context;
* linked workspaces must be ``privacy="dev"`` and not nextcloud-synced, the
  same gate ``harness_bridge._workspace_curator_check`` applies to Curator
  offloading, so artifacts never land in a private or externally synced tree.

No response ever contains a Curator URL, token, or raw upstream error body:
upstream details are logged server-side and answered with a generic reason.

Curator code review endpoints (new):
* reading needs access to a workspace that is linked to that job
* a comment or a verdict needs an admin, as the plan's confirmation rule says
* the author is the signed-in user, set by the server
* upstream errors are answered generically; the token and address never reach a browser
* pass 409 stale through
* an older Curator without these endpoints: "not available", no crash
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
_REVIEW_UNAVAILABLE_DETAIL = "Curator review endpoints are not available on this Curator version."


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


# --------------------------------------------------------------------------- #
# Curator code review endpoints
# --------------------------------------------------------------------------- #
#
# Permission model:
# - Reading (reviews list, diff, file, comments) needs access to a workspace
#   that is linked to that job (any authenticated user whose workspace listing
#   includes the workspace).
# - Writing (comments, verdict, edits) needs admin, as the plan's confirmation
#   rule says.
# - The author is the signed-in user, set by the server.
# - Upstream errors are answered generically; the token and address never
#   reach a browser.
# - Pass 409 stale through.
# - An older Curator without these endpoints: "not available", no crash.
# --------------------------------------------------------------------------- #


def _review_error_response(exc: Exception) -> HTTPException:
    """Map Curator review call errors to HTTP responses."""
    if isinstance(exc, CuratorUnavailable):
        log.warning("[curator-workspace] curator unavailable: %s", exc)
        return HTTPException(status_code=503, detail={"error": "curator_unavailable", "message": _UNAVAILABLE_DETAIL})
    if isinstance(exc, RuntimeError) and "not available" in str(exc).lower():
        return HTTPException(status_code=501, detail={"error": "not_available", "message": _REVIEW_UNAVAILABLE_DETAIL})
    if isinstance(exc, workspace_api.WorkspaceError):
        log.warning("[curator-workspace] workspace error: %s", exc)
        return HTTPException(status_code=502, detail={"error": "workspace_unavailable", "message": _WORKSPACE_UNAVAILABLE_DETAIL})
    if isinstance(exc, ValueError):
        return HTTPException(status_code=400, detail=str(exc))
    log.warning("[curator-workspace] unexpected error: %s", exc)
    return HTTPException(status_code=500, detail="internal error")


def _ensure_job_linked(links: list[dict[str, Any]], job_id: str) -> None:
    """Raise 404 if job_id is not in the linked jobs list."""
    if job_id not in {link["job_id"] for link in links}:
        raise HTTPException(status_code=404, detail={"error": "link_not_found"})


async def _curator_review_call(
    method: str,
    path: str,
    *,
    payload: dict[str, Any] | None = None,
    timeout: float = 30.0,
) -> tuple[int, dict[str, Any]]:
    """Call Curator review endpoint; raises on transport/unavailable errors."""
    from services.gateway import harness_bridge

    try:
        return await harness_bridge._curator_http(method, path, payload=payload, timeout=timeout)
    except RuntimeError as exc:
        raise CuratorUnavailable(str(exc)) from exc
    except Exception as exc:  # aiohttp connection/timeout errors and friends
        raise CuratorUnavailable(f"Curator request failed: {exc}") from exc


@router.get("/api/curator-workspace/reviews")
async def list_reviews(
    request: Request,
    state: str = Query("waiting", pattern="^(waiting|all)$"),
    limit: int = Query(50, ge=1, le=200),
    workspace_id: str = Query(...),
):
    """List reviews waiting for human input (or all), filtered to linked jobs."""
    user = await _user(request)
    try:
        workspace_id = validate_workspace_id(workspace_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    await _workspace_target(user, workspace_id)
    try:
        links = await read_links(workspace_id, user)
    except Exception as exc:
        raise _review_error_response(exc) from exc
    linked_job_ids = {link["job_id"] for link in links}
    try:
        status_code, body = await _curator_review_call("GET", f"/api/reviews?state={state}&limit={limit}")
    except Exception as exc:
        raise _review_error_response(exc) from exc
    if status_code >= 400:
        if status_code == 404 or (status_code == 501 and isinstance(body, dict) and "not available" in str(body).lower()):
            return {"reviews": [], "total": 0}
        raise _review_error_response(RuntimeError(f"Curator returned {status_code}"))
    reviews = body.get("reviews") or []
    # Filter to only linked jobs
    filtered = [r for r in reviews if r.get("job_id") in linked_job_ids]
    return {"reviews": filtered, "total": len(filtered)}


@router.get("/api/curator-workspace/jobs/{job_id}/diff")
async def get_job_diff(
    request: Request,
    job_id: str,
    base: str = Query(""),
    head: str = Query(""),
    context: int = Query(3, ge=0, le=10),
    workspace_id: str = Query(...),
):
    """Get the diff for a Curator job, proxied from Curator."""
    user = await _user(request)
    try:
        job_id = validate_job_id(job_id)
        workspace_id = validate_workspace_id(workspace_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    await _workspace_target(user, workspace_id)
    try:
        links = await read_links(workspace_id, user)
    except Exception as exc:
        raise _review_error_response(exc) from exc
    _ensure_job_linked(links, job_id)

    params = []
    if base:
        params.append(f"base={quote(base, safe='')}")
    if head:
        params.append(f"head={quote(head, safe='')}")
    if context != 3:
        params.append(f"context={context}")
    query = "&".join(params)
    path = f"/api/jobs/{quote(job_id, safe='')}/diff" + (f"?{query}" if query else "")

    try:
        status_code, body = await _curator_review_call("GET", path)
    except Exception as exc:
        raise _review_error_response(exc) from exc
    if status_code == 404:
        raise HTTPException(status_code=404, detail={"error": "diff_not_found"})
    if status_code >= 400:
        raise _review_error_response(RuntimeError(f"Curator returned {status_code}"))
    return body


@router.get("/api/curator-workspace/jobs/{job_id}/diff/file")
async def get_job_diff_file(
    request: Request,
    job_id: str,
    path: str = Query(...),
    base: str = Query(""),
    head: str = Query(""),
    context: int = Query(3, ge=0, le=10),
    from_hunk: int | None = Query(None, ge=0),
    workspace_id: str = Query(...),
):
    """Get a single file's diff from a Curator job, proxied from Curator."""
    user = await _user(request)
    try:
        job_id = validate_job_id(job_id)
        workspace_id = validate_workspace_id(workspace_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    await _workspace_target(user, workspace_id)
    try:
        links = await read_links(workspace_id, user)
    except Exception as exc:
        raise _review_error_response(exc) from exc
    _ensure_job_linked(links, job_id)

    params = [f"path={quote(path, safe='')}"]
    if base:
        params.append(f"base={quote(base, safe='')}")
    if head:
        params.append(f"head={quote(head, safe='')}")
    if context != 3:
        params.append(f"context={context}")
    if from_hunk is not None:
        params.append(f"from_hunk={from_hunk}")
    query = "&".join(params)
    curator_path = f"/api/jobs/{quote(job_id, safe='')}/diff/file?{query}"

    try:
        status_code, body = await _curator_review_call("GET", curator_path)
    except Exception as exc:
        raise _review_error_response(exc) from exc
    if status_code == 404:
        raise HTTPException(status_code=404, detail={"error": "file_not_found"})
    if status_code >= 400:
        raise _review_error_response(RuntimeError(f"Curator returned {status_code}"))
    return body


@router.get("/api/curator-workspace/jobs/{job_id}/diff/lines")
async def get_job_diff_lines(
    request: Request,
    job_id: str,
    path: str = Query(...),
    side: str = Query("new", pattern="^(old|new)$"),
    start: int = Query(..., ge=1),
    end: int = Query(..., ge=1),
    workspace_id: str = Query(...),
):
    """Expand context lines for a diff file, proxied from Curator."""
    user = await _user(request)
    try:
        job_id = validate_job_id(job_id)
        workspace_id = validate_workspace_id(workspace_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    await _workspace_target(user, workspace_id)
    try:
        links = await read_links(workspace_id, user)
    except Exception as exc:
        raise _review_error_response(exc) from exc
    _ensure_job_linked(links, job_id)

    params = [
        f"path={quote(path, safe='')}",
        f"side={side}",
        f"start={start}",
        f"end={end}",
    ]
    query = "&".join(params)
    curator_path = f"/api/jobs/{quote(job_id, safe='')}/diff/lines?{query}"

    try:
        status_code, body = await _curator_review_call("GET", curator_path)
    except Exception as exc:
        raise _review_error_response(exc) from exc
    if status_code == 404:
        raise HTTPException(status_code=404, detail={"error": "lines_not_found"})
    if status_code >= 400:
        raise _review_error_response(RuntimeError(f"Curator returned {status_code}"))
    return body


@router.get("/api/curator-workspace/jobs/{job_id}/comments")
async def get_job_comments(
    request: Request,
    job_id: str,
    workspace_id: str = Query(...),
):
    """Get comments for a Curator job, proxied from Curator."""
    user = await _user(request)
    try:
        job_id = validate_job_id(job_id)
        workspace_id = validate_workspace_id(workspace_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    await _workspace_target(user, workspace_id)
    try:
        links = await read_links(workspace_id, user)
    except Exception as exc:
        raise _review_error_response(exc) from exc
    _ensure_job_linked(links, job_id)

    try:
        status_code, body = await _curator_review_call("GET", f"/api/jobs/{quote(job_id, safe='')}/comments")
    except Exception as exc:
        raise _review_error_response(exc) from exc
    if status_code == 404:
        raise HTTPException(status_code=404, detail={"error": "comments_not_found"})
    if status_code >= 400:
        raise _review_error_response(RuntimeError(f"Curator returned {status_code}"))
    return body


@router.post("/api/curator-workspace/jobs/{job_id}/comments")
async def post_job_comment(
    request: Request,
    job_id: str,
    workspace_id: str = Query(...),
):
    """Post a comment on a Curator job (admin only)."""
    admin = await _admin(request)
    body = await _json_body(request)
    try:
        job_id = validate_job_id(job_id)
        workspace_id = validate_workspace_id(workspace_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    await _workspace_target(admin, workspace_id)
    try:
        links = await read_links(workspace_id, admin)
    except Exception as exc:
        raise _review_error_response(exc) from exc
    _ensure_job_linked(links, job_id)

    # Validate required fields
    path = str(body.get("path", "") or "").strip()
    side = str(body.get("side", "") or "").strip() if body.get("side") else None
    line = body.get("line")
    start_line = body.get("start_line")
    comment_body = str(body.get("body", "") or "").strip()
    head_sha = str(body.get("head_sha", "") or "").strip()

    if not path and not comment_body:
        raise HTTPException(status_code=400, detail="body is required for general comments")
    if side and side not in ("old", "new"):
        raise HTTPException(status_code=400, detail="side must be 'old' or 'new'")

    # A comment may carry a replacement-text suggestion ("Suggest a change");
    # it is forwarded as its own field so the brief can show the exact
    # replacement for the commented lines.
    suggestion = body.get("suggestion")
    if suggestion is not None and not isinstance(suggestion, str):
        raise HTTPException(status_code=400, detail="suggestion must be text")

    payload = {
        "path": path,
        "side": side,
        "line": line,
        "start_line": start_line,
        "body": comment_body,
        "head_sha": head_sha,
        "author": admin,
    }
    if isinstance(suggestion, str):
        payload["suggestion"] = suggestion

    try:
        status_code, response = await _curator_review_call(
            "POST", f"/api/jobs/{quote(job_id, safe='')}/comments", payload=payload
        )
    except Exception as exc:
        raise _review_error_response(exc) from exc
    if status_code == 404:
        raise HTTPException(status_code=404, detail={"error": "job_not_found"})
    if status_code >= 400:
        # Pass through 409 stale etc.
        raise HTTPException(status_code=status_code, detail=response)
    _audit("curator_workspace.comment_created", user=admin, workspace_id=workspace_id, job_id=job_id)
    return response


@router.patch("/api/curator-workspace/comments/{comment_id}")
async def patch_comment(
    request: Request,
    comment_id: str,
    workspace_id: str = Query(...),
):
    """Update a comment (admin only; drafts only for body/resolved)."""
    admin = await _admin(request)
    body = await _json_body(request)
    try:
        workspace_id = validate_workspace_id(workspace_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    await _workspace_target(admin, workspace_id)
    # No direct link check here - Curator validates ownership

    payload = {}
    if "body" in body:
        payload["body"] = str(body["body"] or "").strip()
    if "resolved" in body:
        payload["resolved"] = bool(body["resolved"])
    if not payload:
        raise HTTPException(status_code=400, detail="body or resolved is required")

    try:
        status_code, response = await _curator_review_call(
            "PATCH", f"/api/comments/{quote(comment_id, safe='')}", payload=payload
        )
    except Exception as exc:
        raise _review_error_response(exc) from exc
    if status_code == 404:
        raise HTTPException(status_code=404, detail={"error": "comment_not_found"})
    if status_code >= 400:
        raise HTTPException(status_code=status_code, detail=response)
    _audit("curator_workspace.comment_updated", user=admin, workspace_id=workspace_id, comment_id=comment_id)
    return response


@router.delete("/api/curator-workspace/comments/{comment_id}")
async def delete_comment(
    request: Request,
    comment_id: str,
    workspace_id: str = Query(...),
):
    """Delete a draft comment (admin only)."""
    admin = await _admin(request)
    try:
        workspace_id = validate_workspace_id(workspace_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    await _workspace_target(admin, workspace_id)

    try:
        status_code, response = await _curator_review_call(
            "DELETE", f"/api/comments/{quote(comment_id, safe='')}"
        )
    except Exception as exc:
        raise _review_error_response(exc) from exc
    if status_code == 404:
        raise HTTPException(status_code=404, detail={"error": "comment_not_found"})
    if status_code >= 400:
        raise HTTPException(status_code=status_code, detail=response)
    _audit("curator_workspace.comment_deleted", user=admin, workspace_id=workspace_id, comment_id=comment_id)
    return response


@router.post("/api/curator-workspace/jobs/{job_id}/verdict")
async def post_job_verdict(
    request: Request,
    job_id: str,
    workspace_id: str = Query(...),
):
    """Submit a review verdict (admin only). Four choices: approve, send_back, disapprove, comment."""
    admin = await _admin(request)
    body = await _json_body(request)
    try:
        job_id = validate_job_id(job_id)
        workspace_id = validate_workspace_id(workspace_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    await _workspace_target(admin, workspace_id)
    try:
        links = await read_links(workspace_id, admin)
    except Exception as exc:
        raise _review_error_response(exc) from exc
    _ensure_job_linked(links, job_id)

    verdict = str(body.get("verdict", "") or "").strip().lower()
    if verdict not in ("approve", "send_back", "disapprove", "comment"):
        raise HTTPException(status_code=400, detail="verdict must be one of: approve, send_back, disapprove, comment")

    verdict_body = str(body.get("body", "") or "").strip()
    head_sha = str(body.get("head_sha", "") or "").strip()
    idempotency_key = str(body.get("idempotency_key", "") or "").strip()
    comments = body.get("comments")
    # Ensure send_back/disapprove has a reason: either body or comments
    if verdict in ("send_back", "disapprove") and not verdict_body and not comments:
        raise HTTPException(status_code=400, detail=f"{verdict} requires a body or comments")
    # Use comments as body when body is empty (rejection reason)
    if not verdict_body and comments:
        verdict_body = str(comments)
    payload = {
        "verdict": verdict,
        "body": verdict_body,
        "head_sha": head_sha,
        "author": admin,
        "idempotency_key": idempotency_key,
    }

    try:
        status_code, response = await _curator_review_call(
            "POST", f"/api/jobs/{quote(job_id, safe='')}/verdict", payload=payload
        )
    except Exception as exc:
        raise _review_error_response(exc) from exc
    if status_code == 404:
        raise HTTPException(status_code=404, detail={"error": "job_not_found"})
    if status_code >= 400:
        # Pass through 409 stale etc.
        raise HTTPException(status_code=status_code, detail=response)
    _audit(
        "curator_workspace.verdict_submitted",
        user=admin,
        workspace_id=workspace_id,
        job_id=job_id,
        verdict=verdict,
    )
    return response


@router.get("/api/curator-workspace/jobs/{job_id}/file")
async def get_job_file(
    request: Request,
    job_id: str,
    path: str = Query(...),
    ref: str = Query(""),
    workspace_id: str = Query(...),
):
    """Get a file from a Curator job's branch (for 'Change code myself' editor)."""
    user = await _user(request)
    try:
        job_id = validate_job_id(job_id)
        workspace_id = validate_workspace_id(workspace_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    await _workspace_target(user, workspace_id)
    try:
        links = await read_links(workspace_id, user)
    except Exception as exc:
        raise _review_error_response(exc) from exc
    _ensure_job_linked(links, job_id)

    params = [f"path={quote(path, safe='')}"]
    if ref:
        params.append(f"ref={quote(ref, safe='')}")
    query = "&".join(params)
    curator_path = f"/api/jobs/{quote(job_id, safe='')}/file?{query}"

    try:
        status_code, response = await _curator_review_call("GET", curator_path)
    except Exception as exc:
        raise _review_error_response(exc) from exc
    if status_code == 404:
        raise HTTPException(status_code=404, detail={"error": "file_not_found"})
    if status_code == 413:
        raise HTTPException(status_code=413, detail=response)
    if status_code == 415:
        raise HTTPException(status_code=415, detail=response)
    if status_code >= 400:
        raise _review_error_response(RuntimeError(f"Curator returned {status_code}"))
    return response


@router.post("/api/curator-workspace/jobs/{job_id}/edits")
async def post_job_edits(
    request: Request,
    job_id: str,
    workspace_id: str = Query(...),
):
    """Apply edits to files in a Curator job's worktree (admin only; 'Change code myself')."""
    admin = await _admin(request)
    body = await _json_body(request)
    try:
        job_id = validate_job_id(job_id)
        workspace_id = validate_workspace_id(workspace_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    await _workspace_target(admin, workspace_id)
    try:
        links = await read_links(workspace_id, admin)
    except Exception as exc:
        raise _review_error_response(exc) from exc
    _ensure_job_linked(links, job_id)

    files = body.get("files")
    if not isinstance(files, list) or not files:
        raise HTTPException(status_code=400, detail="files array is required")
    for f in files:
        if not isinstance(f, dict) or not f.get("path"):
            raise HTTPException(status_code=400, detail="each file must have a path")
        if "blob_sha" not in f:
            raise HTTPException(status_code=400, detail="each file must have blob_sha")

    message = str(body.get("message", "") or "").strip()
    head_sha = str(body.get("head_sha", "") or "").strip()
    idempotency_key = str(body.get("idempotency_key", "") or "").strip()

    if not message:
        raise HTTPException(status_code=400, detail="message is required")
    if not head_sha:
        raise HTTPException(status_code=400, detail="head_sha is required")

    payload = {
        "files": files,
        "message": message,
        "head_sha": head_sha,
        "author": admin,
        "idempotency_key": idempotency_key,
    }

    try:
        status_code, response = await _curator_review_call(
            "POST", f"/api/jobs/{quote(job_id, safe='')}/edits", payload=payload
        )
    except Exception as exc:
        raise _review_error_response(exc) from exc
    if status_code == 404:
        raise HTTPException(status_code=404, detail={"error": "job_not_found"})
    if status_code >= 400:
        # Pass through 409 stale/running/uncommitted, 413, 415 etc.
        raise HTTPException(status_code=status_code, detail=response)
    _audit(
        "curator_workspace.edits_committed",
        user=admin,
        workspace_id=workspace_id,
        job_id=job_id,
        files_changed=response.get("files_changed"),
    )
    return response
