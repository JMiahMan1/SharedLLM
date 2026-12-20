"""Artifact contract for Alpaca Curator runs synchronized into Workspaces.

This module is the *pure* half of the Curator workspace-artifacts slice (see
``docs/CURATOR_UI_WORKSPACES_PLAN.md``): versioned, model-neutral
serializers and renderers that turn Curator job data plus its event history
into the three workspace artifacts, and the merge rules that keep repeated
syncs idempotent. It performs no I/O and knows nothing about HTTP, Redis, or
which model ran a job -- ``services.gateway.curator_workspace_sync`` owns the
transport and ``services.gateway.curator_workspace_routes`` owns the API.

The artifact contract (``ARTIFACT_CONTRACT_VERSION``) versioned in every file:

``curator/run-<job_id>/run.json``
    The machine-readable run record: job id, workspace id, state, resolved
    model, worktree/branch, base/commit SHAs, timestamps, review verdict,
    derived TODO/blocker summaries, and ``last_event_sequence`` (the sync
    cursor). Written ONLY by the sync worker; a pure function of the Curator
    job row + event history, so re-syncing unchanged data is byte-identical.

``curator/run-<job_id>/TODO.md``
    A human-editable checklist. The sync worker derives the checklist items
    from the job lifecycle, but preserves checkbox states the user set from
    Workspaces (matched by the stable ``curator-item`` markers) and keeps the
    free-form ``## Notes`` section verbatim. User TODO edits are source
    comments for the operator session; they never mutate Curator execution.

``curator/run-<job_id>/progress.md``
    A chronological, sanitized digest of the Curator event log (heartbeats
    excluded), oldest first. Fully derived; no local edits are preserved.

Sanitization rules (applied to every string that reaches an artifact):

* credential-shaped substrings (API keys, tokens, bearer tokens, private key
  blocks, ``password=``-style assignments, JWTs, cloud access key ids) are
  replaced with ``[redacted]``;
* absolute filesystem paths and URLs are replaced (they are server details,
  not run data); Curator worktree names are reduced to their base name;
* long free-text fields are truncated to bounded lengths.

No raw prompts, brief bodies, household values, or Curator credentials ever
enter an artifact: the brief is referenced by its SHA only.
"""

from __future__ import annotations

import json
import re
from typing import Any

#: Bumped when the on-disk shape of an artifact changes in a way a reader
#: (UI, sync worker, or a future merge) must distinguish. Embedded in run.json
#: as ``artifact_contract`` and in the HTML comments of the markdown files.
ARTIFACT_CONTRACT_VERSION = 1

#: Workspace-relative directory prefix for one run's artifacts.
ARTIFACT_DIR_PREFIX = "curator/run-"

#: The workspace-relative path of the per-workspace link registry.
LINKS_FILE = "curator/links.json"

RUN_JSON_NAME = "run.json"
TODO_MD_NAME = "TODO.md"
PROGRESS_MD_NAME = "progress.md"

#: Write order for one atomic-enough artifact update: the two views first,
#: run.json (which carries the sync cursor) last, so an interrupted update is
#: self-healing on the next sync.
ARTIFACT_WRITE_ORDER = (PROGRESS_MD_NAME, TODO_MD_NAME, RUN_JSON_NAME)

#: Curator job ids look like ``job_<16 hex>`` (curator.store.new_id); workspace
#: ids are slugs. Both are validated with one conservative pattern so a crafted
#: id can never escape ``curator/run-<job_id>/`` or break the file API.
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{2,79}$")

# ---------------------------------------------------------------------------
# Job/event vocabulary (mirrors alpaca-curator; kept literal so artifacts stay
# model-neutral and the gateway never imports the Curator service)
# ---------------------------------------------------------------------------

ACTIVE_JOB_STATES = frozenset({"requested", "queued", "running", "cancelling"})
TERMINAL_JOB_STATES = frozenset({"done", "failed", "awaiting_review", "cancelled", "rejected"})

#: Event types that mean "a human is needed" or "the run is stuck".
ISSUE_EVENT_TYPES = frozenset({"NEEDS_HUMAN", "STALLED", "FAILED"})

#: Routine ticks never rendered into progress.md.
NOISE_EVENT_TYPES = frozenset({"HEARTBEAT", "IDLE15m", "STALL_CHECK"})

# ---------------------------------------------------------------------------
# Sanitization
# ---------------------------------------------------------------------------

_REDACTED = "[redacted]"

_SECRET_RES: tuple[re.Pattern[str], ...] = (
    re.compile(r"gh[pousr]_[A-Za-z0-9]{16,}"),
    re.compile(r"github_pat_[A-Za-z0-9_]{16,}"),
    re.compile(r"sk-[A-Za-z0-9_\-]{16,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"xox[baprs]-[A-Za-z0-9\-]{10,}"),
    re.compile(r"eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}(?:\.[A-Za-z0-9_\-]{8,})?"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"(?i)\b(?:password|passwd|pwd|secret|token|api[_-]?key|access[_-]?key)\b\s*[:=]\s*[^\s,;\"']+" ),
    re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=\-]{12,}"),
)

#: Absolute paths under well-known roots are server details, not run data.
_ABS_PATH_RE = re.compile(r"(?<![\w.~])/(?:app|home|root|var|usr|etc|srv|opt|tmp|mnt|media|data)/[^\s\"'<>]*")

_URL_RE = re.compile(r"(?:https?|ssh|git)://[^\s\"'<>]+")

#: Bounds for rendered free text (kept well under the workspace file API's
#: 60 KB read default so an artifact never truncates on read-back).
TITLE_LIMIT = 200
SUMMARY_LIMIT = 240
FIELD_LIMIT = 400


def sanitize_text(value: Any, *, limit: int = FIELD_LIMIT) -> str:
    """One deterministic, artifact-safe rendering of a Curator-supplied value.

    Redacts credential shapes, absolute paths and URLs, collapses whitespace,
    and truncates to ``limit`` characters. Never raises.
    """
    if value is None:
        return ""
    if not isinstance(value, str):
        value = str(value)
    text = value
    for pattern in _SECRET_RES:
        text = pattern.sub(_REDACTED, text)
    text = _URL_RE.sub("[url]", text)
    text = _ABS_PATH_RE.sub("[path]", text)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > limit:
        suffix = "..."
        if limit > len(suffix):
            text = text[: limit - len(suffix)].rstrip() + suffix
        else:
            text = text[:limit]
    return text


def sanitize_worktree(raw: Any) -> str:
    """A Curator worktree reference reduced to its base name (no server path)."""
    text = str(raw or "").strip()
    if not text:
        return ""
    return sanitize_text(text.rsplit("/", 1)[-1], limit=120)


def _sanitize_value(value: Any, *, depth: int = 0) -> Any:
    """Recursively sanitize a JSON-ish payload value (bounded depth)."""
    if depth > 6:
        return _REDACTED
    if isinstance(value, str):
        return sanitize_text(value)
    if isinstance(value, bool) or value is None or isinstance(value, (int, float)):
        return value
    if isinstance(value, dict):
        return {str(k): _sanitize_value(v, depth=depth + 1) for k, v in sorted(value.items())}
    if isinstance(value, (list, tuple)):
        return [_sanitize_value(v, depth=depth + 1) for v in list(value)[:50]]
    return sanitize_text(value)


def sanitize_payload(payload: Any) -> Any:
    """Public helper: a sanitized, deterministic copy of a Curator payload."""
    return _sanitize_value(payload if isinstance(payload, dict) else {"value": payload})


# ---------------------------------------------------------------------------
# ID + path validation
# ---------------------------------------------------------------------------


def validate_job_id(job_id: Any) -> str:
    """Return the validated Curator job id or raise ``ValueError``.

    No silent stripping: an id with stray whitespace is rejected, so callers
    normalize (or fail) explicitly instead of accepting lookalike ids.
    """
    text = str(job_id or "")
    if not _ID_RE.match(text):
        raise ValueError("invalid job id: expected 3-80 chars of letters, digits, '_' or '-'")
    return text


def validate_workspace_id(workspace_id: Any) -> str:
    """Return the validated workspace id or raise ``ValueError`` (no stripping)."""
    text = str(workspace_id or "")
    if not _ID_RE.match(text):
        raise ValueError("invalid workspace id: expected 3-80 chars of letters, digits, '_' or '-'")
    return text


def artifact_dir(job_id: Any) -> str:
    """Workspace-relative directory holding one run's artifacts."""
    return f"{ARTIFACT_DIR_PREFIX}{validate_job_id(job_id)}"


def run_json_path(job_id: Any) -> str:
    return f"{artifact_dir(job_id)}/{RUN_JSON_NAME}"


def todo_path(job_id: Any) -> str:
    return f"{artifact_dir(job_id)}/{TODO_MD_NAME}"


def progress_path(job_id: Any) -> str:
    return f"{artifact_dir(job_id)}/{PROGRESS_MD_NAME}"


# ---------------------------------------------------------------------------
# Derivation: TODO items, blockers, next steps (pure functions of job+events)
# ---------------------------------------------------------------------------

#: The deterministic lifecycle checklist. ``owner`` is "curator" for execution
#: steps the run performs itself and "workspace" for steps a person decides.
_TODO_TEMPLATE: tuple[dict[str, str], ...] = (
    {"id": "impl", "title": "Implement the brief", "owner": "curator",
     "acceptance": "The brief's changes are committed on the run branch."},
    {"id": "verify", "title": "Run verification and fixups", "owner": "curator",
     "acceptance": "Lint/typecheck/tests ran; any fixups are committed."},
    {"id": "review", "title": "Review results and record a verdict", "owner": "workspace",
     "acceptance": "An operator accepted or rejected the review round."},
    {"id": "finish", "title": "Complete the run", "owner": "curator",
     "acceptance": "The run reached a terminal state and its report was written."},
)


def _event_types(events: list[dict[str, Any]]) -> set[str]:
    return {str(e.get("type") or "") for e in events}


def _latest_by_type(events: list[dict[str, Any]], event_type: str) -> dict[str, Any] | None:
    found = None
    for event in events:
        if str(event.get("type") or "") == event_type:
            found = event
    return found


def derive_todos(job: dict[str, Any], events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Deterministic lifecycle checklist for one job + its event history.

    Each item: ``{id, title, status, owner, acceptance}`` where status is one
    of ``pending``/``in_progress``/``done``. Statuses are a pure function of
    the job state and the event types seen, so re-deriving is idempotent.
    """
    state = str(job.get("state") or "").strip()
    types = _event_types(events)
    commits = int(job.get("commits") or 0)
    attempts = int(job.get("attempts") or 0)
    review = job.get("review") if isinstance(job.get("review"), dict) else None

    has_commit = "COMMIT" in types or commits > 0
    has_fixup = "VERIFY_FIXUP" in types
    has_findings = "AI_REVIEW_FINDINGS" in types

    items: list[dict[str, Any]] = []
    for template in _TODO_TEMPLATE:
        item_id = template["id"]
        if item_id == "impl":
            if state == "done" or has_commit:
                status = "done"
            elif state in ("running", "cancelling") or attempts > 0:
                status = "in_progress"
            else:
                status = "pending"
        elif item_id == "verify":
            if state == "done" or has_fixup:
                status = "done"
            elif state == "running" or has_commit:
                status = "in_progress"
            else:
                status = "pending"
        elif item_id == "review":
            if review is not None and review.get("decision"):
                status = "done"
            elif state == "awaiting_review" or has_findings:
                status = "in_progress"
            else:
                status = "pending"
        else:  # finish
            if state in ("done", "failed", "cancelled", "rejected"):
                status = "done"
            elif state in ("running", "cancelling"):
                status = "in_progress"
            else:
                status = "pending"
        items.append(
            {
                "id": item_id,
                "title": template["title"],
                "status": status,
                "owner": template["owner"],
                "acceptance": template["acceptance"],
            }
        )
    return items


def derive_blockers(job: dict[str, Any], events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Issue events (NEEDS_HUMAN / STALLED / FAILED) worth surfacing as blockers.

    Each: ``{sequence, type, summary}``, oldest first, bounded.
    """
    blockers: list[dict[str, Any]] = []
    for event in events:
        event_type = str(event.get("type") or "")
        if event_type not in ISSUE_EVENT_TYPES:
            continue
        payload = event.get("payload") if isinstance(event.get("payload"), dict) else {}
        detail = payload.get("reason") or payload.get("note") or payload.get("detail") or ""
        summary = sanitize_text(detail, limit=SUMMARY_LIMIT) or event_type
        blockers.append(
            {"sequence": int(event.get("sequence") or 0), "type": event_type, "summary": summary}
        )
    return blockers[-20:]


def derive_next_steps(job: dict[str, Any], events: list[dict[str, Any]]) -> list[str]:
    """Deterministic 'what happens next' lines for the current job state."""
    state = str(job.get("state") or "").strip()
    review = job.get("review") if isinstance(job.get("review"), dict) else None
    steps: list[str] = []
    if state == "awaiting_review":
        steps.append("Review the AI findings and record a verdict (accept or reject) from the Curator UI.")
    elif state == "done":
        if review is not None and review.get("decision"):
            steps.append("Run complete with a recorded review verdict; no further action needed.")
        else:
            steps.append("Run complete; record a review verdict from the Curator UI if one is still wanted.")
    elif state == "failed":
        steps.append("Inspect the failure digest below, then fix forward or submit a follow-up job.")
    elif state in ("cancelled", "rejected"):
        steps.append("Run ended without merging; submit a new job if the work is still wanted.")
    elif state in ACTIVE_JOB_STATES:
        if _latest_by_type(events, "NEEDS_HUMAN") is not None:
            steps.append("A human input was requested; answer it from the Curator UI to unblock the run.")
        else:
            steps.append("Run in progress; artifacts update automatically after each sync.")
    else:
        steps.append("Run queued; artifacts update automatically after each sync.")
    return steps


# ---------------------------------------------------------------------------
# render_run_json
# ---------------------------------------------------------------------------


def _iso_or_raw(value: Any) -> str | None:
    """Curator timestamps arrive as epoch floats or ISO strings; normalize."""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        from datetime import UTC, datetime

        try:
            return datetime.fromtimestamp(float(value), tz=UTC).isoformat()
        except (OverflowError, OSError, ValueError):
            return None
    return sanitize_text(value, limit=64)


def render_run_json(
    *,
    job_id: str,
    workspace_id: str,
    job: dict[str, Any],
    events: list[dict[str, Any]],
    last_event_sequence: int,
) -> str:
    """The deterministic ``run.json`` content for one sync.

    A pure function of (job row, event history, cursor): the same inputs always
    produce byte-identical output, which is what makes repeated syncs idempotent.
    Server-detail fields (brief paths, owner scope, supervisor internals) are
    deliberately absent; the brief is referenced by SHA only.
    """
    todos = derive_todos(job, events)
    blockers = derive_blockers(job, events)
    review = job.get("review") if isinstance(job.get("review"), dict) else None
    review_out = None
    if review is not None:
        review_out = {
            "decision": sanitize_text(review.get("decision"), limit=64) or None,
            "round": review.get("round"),
            "created_at": _iso_or_raw(review.get("created_at")),
            "note": sanitize_text(review.get("note"), limit=SUMMARY_LIMIT) or None,
        }
    fixups = [sanitize_text(f, limit=SUMMARY_LIMIT) for f in (job.get("fixups") or []) if str(f).strip()]
    record: dict[str, Any] = {
        "artifact_contract": ARTIFACT_CONTRACT_VERSION,
        "job_id": job_id,
        "workspace_id": workspace_id,
        "state": sanitize_text(job.get("state"), limit=32) or None,
        "title": sanitize_text(job.get("title"), limit=TITLE_LIMIT) or None,
        "kind": sanitize_text(job.get("kind"), limit=32) or None,
        "priority": job.get("priority"),
        "lane": sanitize_text(job.get("lane"), limit=32) or None,
        "model": sanitize_text(job.get("model"), limit=120) or None,
        "requested_model": sanitize_text(job.get("requested_model"), limit=120) or None,
        "worktree": sanitize_worktree(job.get("worktree")) or None,
        "branch": sanitize_text(job.get("branch"), limit=120) or None,
        "base_sha": sanitize_text(job.get("base_sha"), limit=64) or None,
        "commits": int(job.get("commits") or 0),
        "last_commit": sanitize_text(job.get("last_commit"), limit=SUMMARY_LIMIT) or None,
        "created_at": _iso_or_raw(job.get("created_at")),
        "updated_at": _iso_or_raw(job.get("updated_at")),
        "started_at": _iso_or_raw(job.get("started_at")),
        "ended_at": _iso_or_raw(job.get("ended_at")),
        "attempts": int(job.get("attempts") or 0),
        "fixups": fixups[-20:],
        "brief_sha": sanitize_text(job.get("brief_sha"), limit=64) or None,
        "review": review_out,
        "blockers": blockers,
        "todos": [
            {"id": item["id"], "title": item["title"], "status": item["status"], "owner": item["owner"]}
            for item in todos
        ],
        "last_event_sequence": int(last_event_sequence),
        "event_count": len(events),
    }
    return json.dumps(record, indent=2, sort_keys=True, default=str) + "\n"


# ---------------------------------------------------------------------------
# render_todo_md (with local-edit preservation)
# ---------------------------------------------------------------------------

_TODO_MARKER_RE = re.compile(
    r"^-\s*\[([ xX])\]\s*(?P<title>.*?)\s*<!--\s*curator-item:(?P<item_id>[a-z0-9_-]+)\s*-->\s*$"
)
_NOTES_HEADING = "## Notes"
_NOTES_COMMENT = (
    "<!-- curator-artifacts:local-section edited from Workspaces; sync preserves this section verbatim -->"
)


def _contract_marker(kind: str, job_id: str) -> str:
    return f"<!-- curator-artifacts {kind} v{ARTIFACT_CONTRACT_VERSION} job={job_id} -->"


def parse_todo_local(previous: str | None) -> tuple[dict[str, bool], str | None]:
    """Extract user-editable state from an existing TODO.md.

    Returns ``(checked_states, notes_section)`` where ``checked_states`` maps
    item id -> checkbox checked, and ``notes_section`` is the verbatim text from
    the ``## Notes`` heading onward (or ``None``). Local state is only honored
    when the previous file carries the current contract marker; a stale or
    foreign file renders fresh.
    """
    # Local state is only honored when the previous file carries the current
    # contract marker; a stale or foreign file renders fresh.
    if not previous or f"curator-artifacts todo v{ARTIFACT_CONTRACT_VERSION}" not in previous:
        return {}, None
    states: dict[str, bool] = {}
    for line in previous.splitlines():
        match = _TODO_MARKER_RE.match(line.strip())
        if match:
            states[match.group("item_id")] = match.group(1).lower() == "x"
    notes: str | None = None
    lines = previous.splitlines()
    for index, line in enumerate(lines):
        if line.strip() == _NOTES_HEADING:
            notes = "\n".join(lines[index:]).rstrip() + "\n"
            break
    return states, notes


def render_todo_md(
    *,
    job_id: str,
    todos: list[dict[str, Any]],
    blockers: list[dict[str, Any]],
    next_steps: list[str],
    previous: str | None = None,
) -> str:
    """The deterministic ``TODO.md`` content, preserving local edits.

    Checkbox states for items that still exist are carried over from
    ``previous`` (the user's edits win for items the derivation still knows);
    the ``## Notes`` section is preserved verbatim. Blockers and next steps are
    Curator-derived and always regenerated.
    """
    local_states, local_notes = parse_todo_local(previous)
    lines: list[str] = [
        f"# Run TODO - {job_id}",
        "",
        _contract_marker("todo", job_id),
        "",
        "Checklist derived from the Alpaca Curator run lifecycle. Checkbox states and the",
        "Notes section are editable from Workspaces and preserved across syncs; they flow",
        "back to the operator session as comments and never mutate the run directly.",
        "",
    ]
    for item in todos:
        item_id = str(item.get("id") or "")
        checked = local_states.get(item_id, item.get("status") == "done")
        box = "x" if checked else " "
        lines.append(f"- [{box}] {item.get('title', '')} <!-- curator-item:{item_id} -->")
        lines.append(f"    - owner: {item.get('owner', 'curator')}")
        lines.append(f"    - acceptance: {item.get('acceptance', '')}")
    lines.append("")
    lines.append("## Blockers")
    if blockers:
        for blocker in blockers:
            lines.append(f"- #{blocker.get('sequence', 0)} {blocker.get('type', '')}: {blocker.get('summary', '')}")
    else:
        lines.append("- (none)")
    lines.append("")
    lines.append("## Next steps")
    if next_steps:
        lines.extend(f"- {step}" for step in next_steps)
    else:
        lines.append("- (none)")
    lines.append("")
    if local_notes:
        lines.append(local_notes.rstrip())
        lines.append("")
    else:
        lines.append(_NOTES_HEADING)
        lines.append(_NOTES_COMMENT)
        lines.append("")
        lines.append("(free-form notes; sync preserves everything under this heading)")
        lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# render_progress_md
# ---------------------------------------------------------------------------

_PROGRESS_LINE_LIMIT = 300


def _event_summary(event: dict[str, Any]) -> str:
    """One deterministic, sanitized summary line for an event."""
    event_type = str(event.get("type") or "?")
    payload = event.get("payload") if isinstance(event.get("payload"), dict) else {}
    if event_type == "JOB_STARTED":
        parts = []
        worktree = sanitize_worktree(payload.get("worktree"))
        if worktree:
            parts.append(f"worktree {worktree}")
        base_sha = sanitize_text(payload.get("base_sha"), limit=12)
        if base_sha:
            parts.append(f"base {base_sha}")
        return ", ".join(parts)
    if event_type == "COMMIT":
        return sanitize_text(payload.get("subject"), limit=SUMMARY_LIMIT)
    if event_type == "VERIFY_FIXUP":
        reasons = payload.get("reasons") or []
        if isinstance(reasons, list) and reasons:
            return sanitize_text(f"{len(reasons)} fixup(s): {', '.join(str(r) for r in reasons[:3])}", limit=SUMMARY_LIMIT)
        return "fixup applied"
    if event_type == "AI_REVIEW_FINDINGS":
        issues = payload.get("issues") or []
        if isinstance(issues, list):
            return sanitize_text(f"{len(issues)} finding(s)", limit=120)
        return "review findings recorded"
    if event_type in ISSUE_EVENT_TYPES or event_type in ("CANCELLED", "CANCEL_REQUESTED", "NEEDS_HUMAN"):
        detail = payload.get("reason") or payload.get("note") or payload.get("was") or ""
        return sanitize_text(detail, limit=SUMMARY_LIMIT) or event_type
    # Generic fallback: compact sanitized payload (deterministic key order).
    try:
        compact = json.dumps(_sanitize_value(payload), sort_keys=True, separators=(",", ":"), default=str)
    except (TypeError, ValueError):
        compact = ""
    return sanitize_text(compact, limit=SUMMARY_LIMIT)


def _format_created_at(value: Any) -> str:
    if value is None or value == "":
        return ""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        from datetime import UTC, datetime

        try:
            return datetime.fromtimestamp(float(value), tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        except (OverflowError, OSError, ValueError):
            return ""
    return sanitize_text(value, limit=32)


def render_progress_md(*, job_id: str, events: list[dict[str, Any]]) -> str:
    """The deterministic ``progress.md`` content: a chronological digest.

    Heartbeats/routine ticks are skipped; lines are ordered by event sequence
    and bounded to the most recent ``_PROGRESS_LINE_LIMIT`` entries.
    """
    visible = [e for e in events if str(e.get("type") or "") not in NOISE_EVENT_TYPES]
    visible.sort(key=lambda e: int(e.get("sequence") or 0))
    truncated = len(visible) > _PROGRESS_LINE_LIMIT
    shown = visible[-_PROGRESS_LINE_LIMIT:] if truncated else visible
    cursor = int(visible[-1].get("sequence") or 0) if visible else 0

    lines: list[str] = [
        f"# Run progress - {job_id}",
        "",
        _contract_marker("progress", job_id),
        "",
        "Chronological digest of the Alpaca Curator event log (oldest first). Sanitized:",
        "credentials, absolute paths, and URLs are redacted; heartbeats omitted.",
        f"Events: {len(visible)} (latest #{cursor}).",
        "",
    ]
    if truncated:
        lines.append(f"_Showing the most recent {len(shown)} of {len(visible)} events._")
        lines.append("")
    if not shown:
        lines.append("(no events yet)")
        lines.append("")
    for event in shown:
        sequence = int(event.get("sequence") or 0)
        created = _format_created_at(event.get("created_at"))
        event_type = str(event.get("type") or "?")
        summary = _event_summary(event)
        stamp = f"{created} " if created else ""
        suffix = f" - {summary}" if summary else ""
        lines.append(f"- {stamp}#{sequence} {event_type}{suffix}")
    lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# build_artifacts + links registry serialization
# ---------------------------------------------------------------------------


def events_cursor(events: list[dict[str, Any]]) -> int:
    """The sync cursor: the highest event sequence seen (0 when empty)."""
    return max((int(e.get("sequence") or 0) for e in events), default=0)


def build_artifacts(
    *,
    job_id: str,
    workspace_id: str,
    job: dict[str, Any],
    events: list[dict[str, Any]],
    previous_todo: str | None = None,
) -> dict[str, str]:
    """Render all three artifacts for one sync, keyed by file name.

    Pure: same inputs -> same outputs. ``previous_todo`` (the current TODO.md
    text, when it exists) supplies the local checkbox/notes state to preserve.
    """
    job_id = validate_job_id(job_id)
    workspace_id = validate_workspace_id(workspace_id)
    cursor = events_cursor(events)
    todos = derive_todos(job, events)
    return {
        RUN_JSON_NAME: render_run_json(
            job_id=job_id,
            workspace_id=workspace_id,
            job=job,
            events=events,
            last_event_sequence=cursor,
        ),
        TODO_MD_NAME: render_todo_md(
            job_id=job_id,
            todos=todos,
            blockers=derive_blockers(job, events),
            next_steps=derive_next_steps(job, events),
            previous=previous_todo,
        ),
        PROGRESS_MD_NAME: render_progress_md(job_id=job_id, events=events),
    }


def parse_run_json(text: str | None) -> dict[str, Any]:
    """Parse an existing run.json; ``{}`` when missing or malformed."""
    if not text:
        return {}
    try:
        parsed = json.loads(text)
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def render_links_file(links: list[dict[str, Any]]) -> str:
    """Deterministic ``curator/links.json`` content for a link registry.

    Each link: ``{job_id, linked_by, linked_at}``, sorted by job id so the file
    is byte-stable across rewrites.
    """
    cleaned = sorted(
        (
            {
                "job_id": str(link.get("job_id") or ""),
                "linked_by": str(link.get("linked_by") or ""),
                "linked_at": str(link.get("linked_at") or ""),
            }
            for link in links
            if str(link.get("job_id") or "")
        ),
        key=lambda link: link["job_id"],
    )
    return json.dumps(
        {"artifact_contract": ARTIFACT_CONTRACT_VERSION, "links": cleaned},
        indent=2,
        sort_keys=True,
    ) + "\n"


class LinksFileError(ValueError):
    """The workspace's ``curator/links.json`` is missing, malformed, or stale."""


def parse_links_file(text: str | None) -> list[dict[str, Any]]:
    """Parse ``curator/links.json``; raise ``LinksFileError`` when unusable."""
    if text is None:
        return []
    try:
        parsed = json.loads(text)
    except (TypeError, ValueError) as exc:
        raise LinksFileError(f"{LINKS_FILE} is not valid JSON") from exc
    if not isinstance(parsed, dict) or not isinstance(parsed.get("links"), list):
        raise LinksFileError(f"{LINKS_FILE} has no links list")
    links: list[dict[str, Any]] = []
    for entry in parsed["links"]:
        if not isinstance(entry, dict):
            raise LinksFileError(f"{LINKS_FILE} contains a non-object link entry")
        job_id = str(entry.get("job_id") or "").strip()
        if not job_id:
            raise LinksFileError(f"{LINKS_FILE} contains a link without a job_id")
        links.append(
            {
                "job_id": job_id,
                "linked_by": str(entry.get("linked_by") or ""),
                "linked_at": str(entry.get("linked_at") or ""),
            }
        )
    return links
