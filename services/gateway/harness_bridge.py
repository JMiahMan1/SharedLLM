"""Safe delegation between Jarvis's four harnesses.
mission), so one harness cannot simply call another's endpoint and hope. This
"""
from __future__ import annotations

import os
import re
from pathlib import Path

import aiohttp

_CURATOR_WORKTREE_PREFIX = "/app/data/curator/worktrees"


# ---------------------------------------------------------------------------
# 0. Alpaca Curator (strictly non-private dev/ops offload)
# ---------------------------------------------------------------------------

_CURATOR_KINDS = frozenset({"backend_agentic", "frontend_ui", "review", "research"})
_CURATOR_OPERATIONS = frozenset({
    "submit", "status", "list", "events", "health", "review", "message", "continue", "cancel",
})
_CURATOR_HARNESSES = frozenset({"opencode", "pi", "claude-code", "codex", "antigravity"})


def _curator_reports_dir(worktree: str = "") -> Path:
    """Return the per-worktree .curator-reports/sessions directory.

    Looks under ``CURATOR_WORKTREE_PREFIX`` for any sub-worktree folder that
    contains a ``.curator-reports/sessions`` directory, and returns that
    directory.  Falls back gracefully when none exist.
    """
    base = Path(_CURATOR_WORKTREE_PREFIX)
    if not base.is_dir():
        return Path()
    # Walk immediate children of the curator worktree prefix
    for child in base.iterdir():
        if child.is_dir():
            candidate = child / ".curator-reports" / "sessions"
            if candidate.is_dir():
                return candidate
    # Also try the literal path when no per-worktree folder is found
    fallback = base / ".curator-reports" / "sessions"
    if fallback.is_dir():
        return fallback
    return Path()


def _read_session_file(session_filename: str) -> str | None:
    """Read a single session file from the per-worktree curator reports folder.

    * ``session_filename`` should be just the stem (e.g. ``"d406f80a8ffe"``)
      without the ``ses_`` prefix and ``.md`` suffix — the function builds the
      final path as ``<reports_dir>/ses_<session_filename>.md``.
    * Returns ``None`` when the file does not exist or cannot be read.
    """
    reports_dir = _curator_reports_dir()
    if not reports_dir:
        return None
    session_file = reports_dir / f"ses_{session_filename}.md"
    if not session_file.is_file():
        return None
    try:
        return session_file.read_text()
    except Exception:
        return None


def read_harness_sessions(harness: str) -> dict[str, str]:
    """Read all earlier session records for a given harness.

    Returns a dict mapping session names (``ses_*.md`` filenames) to their
    content, so a job can move between harnesses and keep its history.

    Only sessions that exist under a per-worktree ``.curator-reports/sessions``
    directory are included.  Returns an empty dict when no such directory is
    found.
    """
    reports_dir = _curator_reports_dir()
    if not reports_dir:
        return {}

    sessions: dict[str, str] = {}
    # Read the INDEX.md for overview
    index_file = reports_dir / "INDEX.md"
    if index_file.is_file():
        sessions["INDEX"] = index_file.read_text()
    # Read all ses_*.md files
    for f in sorted(reports_dir.glob("ses_*.md")):
        if not f.is_file():
            continue
        # f.stem is e.g. "ses_d406f80a8ffeTN6I25WIs3h95R"; strip the leading "ses_"
        session_filename = f.stem[len("ses_"):]  # remove "ses_" prefix
        content = _read_session_file(session_filename)
        if content is not None:
            sessions[f.name] = content
    return sessions


#: Deterministic privacy/secret patterns that MUST stay 100% local and may NEVER
#: be sent to hosted models via Curator (privacy="dev").
_CURATOR_PRIVATE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "secrets or credentials",
        re.compile(
            r"(?i)(?:\.env\b|api[_-]?key|secret[_-]?key|private[_-]?key|ssh[_-]?key|"
            r"fernet|password\s*[:=]|passphrase|bearer\s+[A-Za-z0-9._-]{12,}|"
            r"ghp_[A-Za-z0-9]{20,}|sk-[A-Za-z0-9]{16,}|BEGIN [A-Z ]+ PRIVATE KEY|"
            r"wifi\.conf|update\.key|authorized_keys|id_ed25519|id_rsa|keychain)",
        ),
    ),
    (
        "medical or health records",
        re.compile(
            r"(?i)\b(?:medical records?|health records?|prescriptions?|diagnos(?:is|es)|"
            r"lab results?|doctor(?:'s)? notes?|blood pressure|medication lists?|"
            r"patients?|hipaa|clinic visits?)\b",
        ),
    ),
    (
        "financial or identity records",
        re.compile(
            r"(?i)\b(?:bank accounts?|routing numbers?|credit cards?|tax returns?|"
            r"social security|ssn\b|payroll|w-2|1099|mortgage statements?|"
            r"checking accounts?|savings accounts?)\b",
        ),
    ),
    (
        "private personal or household content",
        re.compile(
            r"(?i)\b(?:private chats?|personal emails?|family messages?|private journals?|"
            r"pastoral notes?|counseling notes?|sermon drafts?|bible study notes?|"
            r"family calendars?|kids.'? locations?|child(?:'s)? schools?|home address|"
            r"confidential|do not share externally|keep (?:this )?private)\b",
        ),
    ),
)


def curator_privacy_refusal(brief: str, worktree: str = "") -> str | None:
    """Return a deterministic refusal when a Curator submission looks private/secret."""
    combined = f"{worktree}\n{brief}"
    for label, pattern in _CURATOR_PRIVATE_PATTERNS:
        if pattern.search(combined):
            return (
                f"Curator refused: brief references {label}. "
                "Keep private, personal, household, or credential work 100% local "
                "(use Raven/Workspace locally instead of DelegateCuratorRequest)."
            )
    return None


def _normalize_curator_worktree(raw: str) -> str | None:
    """Normalize a worktree name or absolute Curator path under CURATOR_WORKTREE_PREFIX."""
    val = str(raw or "").strip()
    if not val or ".." in val.split("/") or "\x00" in val:
        return None
    if val.startswith(CURATOR_WORKTREE_PREFIX + "/"):
        rel = val[len(CURATOR_WORKTREE_PREFIX) + 1:].strip("/")
    elif val.startswith("/"):
        return None
    else:
        rel = val.strip("/")
    if not rel or "/" in rel or rel in (".", ".."):
        return None
    return f"{CURATOR_WORKTREE_PREFIX}/{rel}"


async def _curator_http(
    method: str,
    path: str,
    *,
    payload: dict[str, Any] | None = None,
    timeout: float = 15.0,
) -> tuple[int, Any]:
    """Send an authenticated request to Alpaca Curator."""


    base = os.environ.get("CURATOR_URL", "").strip().rstrip("/")
    if not base:
        raise RuntimeError("CURATOR_URL is not configured in gateway.")
    token = os.environ.get("CURATOR_TOKEN", "").strip()
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    url = f"{base}{path}"
    async with (
        aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout)) as session,
        session.request(method, url, json=payload, headers=headers) as resp,
    ):
        try:
            body = await resp.json()
        except Exception:
            body = {"detail": await resp.text()}
        return resp.status, body


async def _workspace_curator_check(
    workspace_id: str,
    creds: Any,
) -> tuple[bool, str, dict[str, Any]]:
    """Verify a workspace is explicitly opted into privacy='dev' and mint an Auth-Broker lease."""
    caller = _user(creds)
    try:
        from services.gateway import workspace_api

        status, body = await workspace_api.request(
            f"/workspaces?rag_user={quote(caller, safe='')}", {}, method="GET"
        )
    except Exception as exc:
        return False, f"Could not verify workspace privacy: {exc}", {}
    if status >= 400 or not isinstance(body, dict):
        return False, "Could not verify workspace privacy from workspace_runtime.", {}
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
        return False, f"Workspace '{workspace_id}' was not found or is not accessible.", {}
    if str(target.get("privacy") or "private").lower() != "dev":
        return (
            False,
            f"Workspace '{target.get('id', workspace_id)}' is private (local-only). "
            "An admin must set workspace privacy to 'dev' in Workspace settings before "
            "offloading work to Alpaca Curator.",
            {},
        )
    if str(target.get("sync_mode") or "").lower() == "nextcloud":
        return False, "Nextcloud-synced workspaces must stay private and cannot use Alpaca Curator.", {}

    # Best-effort zero-secret Auth-Broker lease so Curator can run tests/git-push
    # through workspace_runtime without ever receiving env_enc or .env secrets.
    lease_info: dict[str, Any] = {}
    try:
        from services.gateway import workspace_api

        l_status, l_body = await workspace_api.request(
            "/internal/curator-broker/leases",
            {"workspace_id": target.get("id", workspace_id), "issued_by": f"jarvis:{caller}"},
            method="POST",
        )
        if l_status < 400 and isinstance(l_body, dict) and l_body.get("token"):
            lease_info = l_body
    except Exception as exc:
        log.debug("[harness_bridge] Curator broker lease skipped: %s", exc)
    return True, "", {"workspace": target, "lease": lease_info}


async def delegate_to_curator(
    operation: str,
    creds: Any,
    *,
    source_harness: str,
    worktree: str = "",
    brief: str = "",
    title: str = "",
    kind: str = "backend_agentic",
    priority: int = 2,
    job_id: str = "",
    text: str = "",
    reason: str = "",
    delivery: str = "queue",
    session_id: str = "",
    harness: str = "",
    state: str = "",
    limit: int | None = None,
    after: int = 0,
    is_non_private_confirmed: bool = False,
    workspace_id: str | None = None,
) -> str:
    """Submit, inspect, steer, or manage strictly non-private jobs on Alpaca Curator (privacy='dev')."""
    source = normalize_source_harness(source_harness, creds)
    refusal = delegation_refusal(source, "curator")
    if refusal:
        return _refused(refusal, delegated_from=source)
    caller = _user(creds)
    if not caller:
        return _failed("DelegateCuratorRequest needs a signed-in caller.", delegated_from=source)

    op = str(operation or "").strip().lower()
    if op not in _CURATOR_OPERATIONS:
        return _failed(
            f"DelegateCuratorRequest operation must be one of {sorted(_CURATOR_OPERATIONS)}.",
            delegated_from=source,
        )

    def _valid_job_id() -> str | None:
        jid = str(job_id or "").strip()
        if not jid or not re.fullmatch(r"[A-Za-z0-9_-]{3,80}", jid):
            return None
        return jid

    if op == "health":
        try:
            h_status, h_body = await _curator_http("GET", "/health")
            o_status, o_body = await _curator_http("GET", "/api/jobs/overview")
            p_status, p_body = await _curator_http("GET", "/api/provider-status")
        except Exception as exc:
            return _failed(f"Curator health request failed: {exc}", delegated_from=source)
        if h_status >= 400:
            return _failed(f"Curator /health returned HTTP {h_status}: {h_body}", delegated_from=source)
        overview = o_body if (o_status < 400 and isinstance(o_body, dict)) else {}
        providers = p_body if (p_status < 400 and isinstance(p_body, (dict, list))) else {}
        return _ok(
            summary="Curator is healthy.",
            health=h_body if isinstance(h_body, dict) else {"raw": h_body},
            overview=overview,
            providers=providers,
            delegated_from=source,
        )

    if op == "list":
        capped_limit = max(1, min(int(limit or 15), 50))
        state_filter = str(state or "").strip().lower()
        try:
            status, body = await _curator_http("GET", "/api/jobs")
        except Exception as exc:
            return _failed(f"Curator request failed: {exc}", delegated_from=source)
        if status >= 400:
            return _failed(f"Curator returned HTTP {status}: {body}", delegated_from=source)
        jobs = body.get("jobs", []) if isinstance(body, dict) else []
        filtered = [
            j for j in jobs
            if isinstance(j, dict) and (not state_filter or str(j.get("state") or "").lower() == state_filter)
        ]
        compact = [
            {
                "id": j.get("id"),
                "title": j.get("title"),
                "state": j.get("state"),
                "kind": j.get("kind"),
                "model": j.get("model"),
                "worktree": j.get("worktree"),
                "queued_reason": j.get("queued_reason"),
                "landing": j.get("landing"),
                "updated_at": j.get("updated_at"),
            }
            for j in filtered[:capped_limit]
        ]
        return _ok(
            summary=f"Curator lists {len(filtered)} jobs (showing {len(compact)} most recent).",
            jobs=compact,
            count=len(filtered),
            delegated_from=source,
        )

    if op == "status":
        jid = _valid_job_id()
        if not jid:
            return _failed("DelegateCuratorRequest status needs a valid 'job_id'.", delegated_from=source)
        try:
            status, job = await _curator_http("GET", f"/api/jobs/{quote(jid, safe='')}")
            if status >= 400:
                return _failed(f"Curator returned HTTP {status}: {job}", delegated_from=source)
            ev_status, ev_body = await _curator_http(
                "GET", f"/api/jobs/{quote(jid, safe='')}/events?after=0&hide_heartbeats=true"
            )
        except Exception as exc:
            return _failed(f"Curator request failed: {exc}", delegated_from=source)
        events = []
        if ev_status < 400 and isinstance(ev_body, dict):
            raw_events = ev_body.get("events", [])
            if isinstance(raw_events, list):
                events = [
                    {
                        "sequence": e.get("sequence"),
                        "type": e.get("event_type") or e.get("type"),
                        "summary": _cap(str(e.get("payload") or e.get("data") or ""), 240),
                    }
                    for e in raw_events[-8:]
                    if isinstance(e, dict)
                ]
        job_dict = job if isinstance(job, dict) else {}
        job_state = job_dict.get("state") or "unknown"
        model = job_dict.get("model")
        return _ok(
            summary=f"Curator job {jid} is {job_state} (model={model}).",
            job_id=jid,
            title=job_dict.get("title"),
            state=job_state,
            model=model,
            worktree=job_dict.get("worktree"),
            session_id=job_dict.get("session_id"),
            attempts=job_dict.get("attempts"),
            queued_reason=job_dict.get("queued_reason"),
            wait_reason=job_dict.get("wait_reason"),
            rejection_reason=job_dict.get("rejection_reason"),
            landing=job_dict.get("landing"),
            review=job_dict.get("review"),
            ai_issues=job_dict.get("ai_issues"),
            recent_events=events,
            delegated_from=source,
        )

    if op == "events":
        jid = _valid_job_id()
        if not jid:
            return _failed("DelegateCuratorRequest events needs a valid 'job_id'.", delegated_from=source)
        capped_limit = max(1, min(int(limit or 25), 100))
        seq_after = max(0, int(after or 0))
        try:
            ev_status, ev_body = await _curator_http(
                "GET", f"/api/jobs/{quote(jid, safe='')}/events?after={seq_after}&hide_heartbeats=true"
            )
        except Exception as exc:
            return _failed(f"Curator events request failed: {exc}", delegated_from=source)
        if ev_status >= 400:
            return _failed(f"Curator returned HTTP {ev_status}: {ev_body}", delegated_from=source)
        raw_events = ev_body.get("events", []) if isinstance(ev_body, dict) else []
        compact_events = [
            {
                "sequence": e.get("sequence"),
                "type": e.get("event_type") or e.get("type"),
                "created_at": e.get("created_at"),
                "summary": _cap(str(e.get("payload") or e.get("data") or ""), 320),
            }
            for e in raw_events[-capped_limit:]
            if isinstance(e, dict)
        ]
        return _ok(
            summary=f"Fetched {len(compact_events)} non-heartbeat events for Curator job {jid}.",
            job_id=jid,
            events=compact_events,
            count=len(compact_events),
            delegated_from=source,
        )

    if op == "review":
        jid = _valid_job_id()
        if not jid:
            return _failed("DelegateCuratorRequest review needs a valid 'job_id'.", delegated_from=source)
        try:
            j_status, job = await _curator_http("GET", f"/api/jobs/{quote(jid, safe='')}")
            if j_status >= 400:
                return _failed(f"Curator returned HTTP {j_status}: {job}", delegated_from=source)
            c_status, c_body = await _curator_http("GET", f"/api/jobs/{quote(jid, safe='')}/comments")
            d_status, d_body = await _curator_http("GET", f"/api/jobs/{quote(jid, safe='')}/diff")
        except Exception as exc:
            return _failed(f"Curator review request failed: {exc}", delegated_from=source)
        job_dict = job if isinstance(job, dict) else {}
        comments = c_body.get("comments", []) if (c_status < 400 and isinstance(c_body, dict)) else []
        diff_files = d_body.get("files", []) if (d_status < 400 and isinstance(d_body, dict)) else []
        return _ok(
            summary=f"Review snapshot for Curator job {jid} (state={job_dict.get('state')}, {len(diff_files)} files, {len(comments)} comments).",
            job_id=jid,
            title=job_dict.get("title"),
            state=job_dict.get("state"),
            review=job_dict.get("review"),
            ai_issues=job_dict.get("ai_issues"),
            landing=job_dict.get("landing"),
            rejection_reason=job_dict.get("rejection_reason"),
            comments=comments[:20],
            diff_files=diff_files[:40],
            delegated_from=source,
        )

    if op == "message":
        if not _is_admin(creds):
            return _refused("Only an admin may send steering messages to a Curator job.", delegated_from=source)
        jid = _valid_job_id()
        if not jid:
            return _failed("DelegateCuratorRequest message needs a valid 'job_id'.", delegated_from=source)
        msg_text = str(text or brief or "").strip()
        if not msg_text:
            return _failed("DelegateCuratorRequest message needs 'text'.", delegated_from=source)
        privacy_block = curator_privacy_refusal(msg_text)
        if privacy_block:
            return _refused(privacy_block, delegated_from=source)
        mode_delivery = str(delivery or "queue").strip().lower()
        if mode_delivery not in ("queue", "steer"):
            mode_delivery = "queue"
        target_session = str(session_id or "").strip()
        target_cwd = _normalize_curator_worktree(worktree) if worktree else None
        if not target_session or not target_cwd:
            try:
                j_status, job = await _curator_http("GET", f"/api/jobs/{quote(jid, safe='')}")
                if j_status < 400 and isinstance(job, dict):
                    target_session = target_session or str(job.get("session_id") or "")
                    target_cwd = target_cwd or str(job.get("worktree") or "")
            except Exception as exc:
                return _failed(f"Could not inspect Curator job {jid}: {exc}", delegated_from=source)
        reminder_payload: dict[str, Any] = {
            "text": msg_text,
            "delivery": mode_delivery,
            "description": f"Jarvis {source} guidance from {caller}"[:120],
        }
        if target_session:
            reminder_payload["session_id"] = target_session
        if target_cwd:
            reminder_payload["cwd"] = target_cwd
        try:
            r_status, r_body = await _curator_http(
                "POST", f"/api/jobs/{quote(jid, safe='')}/reminders", payload=reminder_payload
            )
        except Exception as exc:
            return _failed(f"Could not send message to Curator job {jid}: {exc}", delegated_from=source)
        if r_status >= 400:
            return _failed(f"Curator rejected message (HTTP {r_status}): {r_body}", delegated_from=source)
        return _ok(
            summary=f"Sent {mode_delivery} message to Curator job {jid}.",
            job_id=jid,
            delivery=mode_delivery,
            reminder=r_body if isinstance(r_body, dict) else {},
            delegated_from=source,
        )

    if op == "cancel":
        if not _is_admin(creds):
            return _refused("Only an admin may cancel a Curator job.", delegated_from=source)
        jid = _valid_job_id()
        if not jid:
            return _failed("DelegateCuratorRequest cancel needs a valid 'job_id'.", delegated_from=source)
        cancel_reason = str(reason or text or f"Cancelled via Jarvis {source} by {caller}").strip()[:300]
        try:
            c_status, c_body = await _curator_http(
                "POST", f"/api/jobs/{quote(jid, safe='')}/cancel", payload={"reason": cancel_reason}
            )
        except Exception as exc:
            return _failed(f"Could not cancel Curator job {jid}: {exc}", delegated_from=source)
        if c_status >= 400:
            return _failed(f"Curator rejected cancel (HTTP {c_status}): {c_body}", delegated_from=source)
        return _ok(
            summary=f"Cancelled Curator job {jid}.",
            job_id=jid,
            result=c_body if isinstance(c_body, dict) else {},
            delegated_from=source,
        )

    if op == "continue":
        if not _is_admin(creds):
            return _refused("Only an admin may continue a Curator job.", delegated_from=source)
        if not is_non_private_confirmed:
            return _refused(
                "Curator refused: set is_non_private_confirmed=true only after confirming "
                "the follow-up brief contains zero private, personal, household, or secret data.",
                delegated_from=source,
            )
        jid = _valid_job_id()
        if not jid:
            return _failed("DelegateCuratorRequest continue needs a valid 'job_id'.", delegated_from=source)
        follow_brief = str(brief or text or "").strip()
        if not follow_brief:
            return _failed("DelegateCuratorRequest continue needs a 'brief'.", delegated_from=source)
        privacy_block = curator_privacy_refusal(follow_brief)
        if privacy_block:
            return _refused(privacy_block, delegated_from=source)
        try:
            c_status, c_body = await _curator_http(
                "POST",
                f"/api/jobs/{quote(jid, safe='')}/continue",
                payload={"brief": follow_brief, "requested_by": f"jarvis:{caller}"[:64]},
            )
        except Exception as exc:
            return _failed(f"Could not continue Curator job {jid}: {exc}", delegated_from=source)
        if c_status >= 400:
            return _failed(f"Curator rejected continue (HTTP {c_status}): {c_body}", delegated_from=source)
        new_id = c_body.get("job_id") or c_body.get("id") if isinstance(c_body, dict) else None
        return _ok(
            summary=f"Continued Curator job {jid} as {new_id or jid}.",
            job_id=new_id or jid,
            continues_job_id=jid,
            state=c_body.get("state") if isinstance(c_body, dict) else "queued",
            delegated_from=source,
        )

    # op == "submit": strict admin + privacy + worktree gates.
    if not _is_admin(creds):
        return _refused(
            "Only an admin may submit jobs to Alpaca Curator.",
            delegated_from=source,
        )
    if not is_non_private_confirmed:
        return _refused(
            "Curator refused: set is_non_private_confirmed=true only after confirming "
            "the brief contains zero private, personal, household, or secret data.",
            delegated_from=source,
        )
    brief_text = str(brief or "").strip()
    if not brief_text:
        return _failed("DelegateCuratorRequest submit needs a 'brief'.", delegated_from=source)

    broker_lease: dict[str, Any] = {}
    resolved_worktree_raw = worktree
    if workspace_id:
        allowed, ws_reason, ws_meta = await _workspace_curator_check(str(workspace_id), creds)
        if not allowed:
            return _refused(ws_reason, workspace_id=workspace_id, delegated_from=source)
        ws_obj = ws_meta.get("workspace") or {}
        broker_lease = ws_meta.get("lease") or {}
        if not str(resolved_worktree_raw or "").strip():
            resolved_worktree_raw = str(ws_obj.get("curator_worktree") or ws_obj.get("id") or "")

    norm_wt = _normalize_curator_worktree(resolved_worktree_raw)
    if norm_wt is None:
        return _refused(
            f"Curator refused: worktree must be a single name under {CURATOR_WORKTREE_PREFIX}.",
            delegated_from=source,
        )
    privacy_block = curator_privacy_refusal(brief_text, norm_wt)
    if privacy_block:
        return _refused(privacy_block, delegated_from=source)

    final_brief = brief_text
    if broker_lease.get("token") and workspace_id:
        import os

        broker_base = (
            os.environ.get("CURATOR_BROKER_PUBLIC_URL")
            or os.environ.get("GATEWAY_EXTERNAL_URL")
            or "http://192.168.2.205:11435"
        ).rstrip("/")
        ws_slug = quote(str(broker_lease.get("workspace_id") or workspace_id), safe="")
        final_brief = (
            f"{brief_text}\n\n"
            "## Workspace Zero-Secret Auth-Broker\n"
            f"- Base URL: `{broker_base}/api/curator-broker/{ws_slug}`\n"
            f"- Lease ID: `{broker_lease.get('lease_id')}` (expires `{broker_lease.get('expires_at')}`)\n"
            f"- Header: `Authorization: Bearer {broker_lease.get('token')}`\n"
            "- Endpoints: `GET /status`, `POST /tests` (`{\"runner\":\"pytest|ruff|vitest\",\"targets\":[]}`), "
            "`POST /git/push` (`{\"branch\":\"feature/...\"}`). Workspace secrets stay server-side and are never exposed.\n"
        )

    job_kind = str(kind or "backend_agentic").strip()
    if job_kind not in _CURATOR_KINDS:
        job_kind = "backend_agentic"
    try:
        prio = max(1, min(int(priority), 9))
    except (TypeError, ValueError):
        prio = 2

    req_body: dict[str, Any] = {
        "worktree": norm_wt,
        "brief": final_brief,
        "kind": job_kind,
        "lane": 2,
        "priority": prio,
        "privacy": "dev",
        "requested_by": f"jarvis:{caller}"[:64],
    }
    clean_title = str(title or "").strip()[:120]
    if clean_title:
        req_body["title"] = clean_title
    clean_harness = str(harness or "").strip().lower()
    if clean_harness in _CURATOR_HARNESSES:
        req_body["harness"] = clean_harness
    try:
        with delegation_context(source):
            status, body = await _curator_http("POST", "/api/jobs", payload=req_body)
    except Exception as exc:
        log.warning("[harness_bridge] Curator delegation failed: %s", exc)
        return _failed(f"Could not submit job to Curator: {exc}", delegated_from=source)
    if status >= 400:
        return _failed(f"Curator rejected job (HTTP {status}): {body}", delegated_from=source)

    submitted_id = body.get("job_id") or body.get("id") if isinstance(body, dict) else None
    return _ok(
        summary=f"Submitted non-private Curator job {submitted_id} ({job_kind}) in {norm_wt}.",
        job_id=submitted_id,
        state=body.get("state") if isinstance(body, dict) else "requested",
        jobs_ahead=body.get("jobs_ahead") if isinstance(body, dict) else None,
        worktree=norm_wt,
        workspace_id=workspace_id,
        broker_lease_id=broker_lease.get("lease_id"),
        privacy="dev",
        delegated_from=source,
    )


#: Keep fire-and-forget workspace turns alive until they finish.
_BACKGROUND_TASKS: set[asyncio.Task] = set()
