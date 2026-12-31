import asyncio
import base64
import contextlib
import hashlib
import ipaddress
import json
import logging
import math
import mimetypes
import os
import re
import shlex
import time
import uuid
from collections.abc import Awaitable, Callable, Iterable, Mapping
from datetime import datetime
from typing import Any, cast
from urllib.parse import urlsplit

import aiohttp
import redis.asyncio as redis

from services.common.backend_health import BackendUnavailable, is_unreachable
from services.common.sanitizer import sanitize_key, sanitize_text
from services.gateway import local_ai, repo_clone_sources, source_store, workspace_read_sources
from services.gateway import reasoning_effort as reff
from services.gateway.artifacts import create_artifact as create_artifact_record
from services.gateway.citations import (
    CITATIONS_OK_MESSAGE,
    MAX_SOURCE_BYTES,
    MISSION_SOURCE_KEY,
    UNVERIFIED_CITATIONS_HEADING,
    CitationProblem,
    citation_gate,
    citation_write_feedback,
    citations_required,
    dropped_verified_sections,
    extract_required_items,
    is_alias_source,
    is_dead_source,
    normalize_url,
    quote_source,
    record_dead_source,
    record_mission_source,
    record_source,
    record_url_alias,
    required_items_for_file,
    salvage_report,
    verified_section_headings,
    verified_sections_with_citations,
    verify_citations,
    verify_required_items,
)
from services.gateway.config import (
    CONTROL_PLANE_URL,
    EXECUTION_SVC,
    IDENTITY_SVC,
    INTERNAL_SECRET,
    RAG_SVC,
    RAVEN_HEARTBEAT_INTERVAL,
    RAVEN_HUNG_INFERENCE_TIMEOUT_S,
    RAVEN_HUNG_THRESHOLD,
    RAVEN_MAX_TOTAL_SECONDS,
    RAVEN_PREEMPTION_WAIT_CAP_SECONDS,
    REDIS_URL,
    STORAGE_SVC,
    WORKSPACE_RUNTIME_SVC,
)
from services.gateway.deliverable_sections import (
    NamedEvidence,
    SectionProgressStall,
    _evidence_key,
    cut_off_section_correction,
    deliverable_descriptions,
    deliverable_progress,
    deliverable_stall_steps,
    deliverable_title_from_path,
    deliverable_write_too_large,
    evidence_batch_nudge,
    extract_named_evidence,
    first_pending_section,
    first_section_research_notice,
    is_write_mode_deliverable_read,
    merge_pending_section_bodies,
    named_evidence_in_text,
    next_section_step,
    progress_notice,
    record_workspace_read,
    remaining_named_evidence,
    render_skeleton,
    required_first_fetch_cap,
    salvage_deliverables,
    section_evidence_hint,
    section_guidance_digest,
    section_patch_guidance,
    section_progress_stall_notice,
    section_progress_stall_steps,
    section_titles_for_deliverable,
    section_write_max_chars,
    stall_notice,
    truncated_write_notice,
    write_mode_after_progress,
    write_mode_refusal,
)
from services.gateway.http_client import get_http_client, shared_http_client
from services.gateway.lesson_evidence import injected_lesson_ids, mission_evidence, mission_gap
from services.gateway.llm_providers import (
    BaseLLMProvider,
    SlotBusyError,
    StreamingThinkingFilter,
    cloud_max_ctx,
    get_mission_provider,
    get_provider,
    strip_thinking_blocks,
)
from services.gateway.mission_discipline import Discipline
from services.gateway.mission_waypoints import (
    create_waypoint as _create_waypoint_record,
)
from services.gateway.mission_waypoints import (
    select_rollback_target,
    waypoints_from_checkpoint,
    waypoints_to_checkpoint,
)
from services.gateway.prompts import PROMPT_RAVEN_PLAN, PROMPT_RAVEN_REFLECTION, load_prompt
from services.gateway.repo_clone_sources import (
    parse_git_checkout,
    parse_git_clone,
    register_clone_source,
    remap_read_paths_after_clone,
    update_clone_refs,
)
from services.gateway.schemas import ResolvedCredentials
from services.gateway.studio import actions as studio_actions
from services.gateway.studio import media as studio_media
from services.gateway.studio import tools as studio_tools
from services.gateway.tool_registry import (
    hub_tool_prompt,
    hub_tool_withheld,
    promote_tool_discriminator,
    restore_tool_sub_action,
)
from services.shared.media_validation import MEDIA_EXTS, media_extension, rewrite_media_extension, validate_media_bytes

_LESSON_MARKERS = ("RULE:", "ROOT CAUSE:", "OUTCOME:", "CONFIDENCE:", "SUPERSEDES:")
_BATCH_RESULTS_KEY = "batch_results"


def _household_zone_name() -> str | None:
    """The household IANA zone for ``user_context.timezone``, or None when unset.

    The Gateway resolves the household zone once at startup (main.py,
    services/common/household_tz.py) and refreshes it when the setting is
    saved. Execution's timer/alarm parsing prefers this propagated zone over
    its own household resolution (services/execution/handlers/timer.py,
    ``_resolve_timer_zone``); None means "no zone known here", and execution
    falls back to the household zone or the server's local zone itself.
    """
    from services.common import household_tz

    try:
        return household_tz.zone_name()
    except household_tz.HouseholdTimeZoneError:
        return None


def _parse_lesson_marker(text: str) -> dict:
    """Best-effort parse of structured lesson fields from free-form text.

    Accepts either `KEY: value` on one line or a `**KEY:** value` markdown
    form. Used so a model that returns prose with our conventional
    markers still yields a structured, reusable lesson.
    """
    out: dict = {}
    if not text:
        return out
    lowered = text.lower()
    import re as _re
    for key in ("supersedes",):
        m = _re.search(rf"{key}\s*[:\-]\s*([^\n]+)", lowered)
        if m:
            ids = _re.findall(r"[A-Za-z0-9_\-]+", m.group(1))
            out[key] = [i for i in ids if i not in ("none", "n/a", "na")]
    for key in ("rule", "root_cause", "outcome", "confidence"):
        # Marker may appear as RULE / ROOT CAUSE / ROOT_CAUSE (case + space/underscore
        # tolerant), optionally wrapped in markdown bold (**RULE:**).
        marker = key.replace("_", r"[ _]")
        m = _re.search(
            rf"(?:^|\n)\s*\*{{0,2}}\s*{marker}\s*[:\-]\s*\*{{0,2}}\s*([^\n]+)",
            text,
            _re.IGNORECASE,
        )
        if m:
            val = m.group(1).strip().strip("*").strip()
            if key == "confidence":
                with contextlib.suppress(TypeError, ValueError, AttributeError):
                    out[key] = float(_re.search(r"[0-9]*\.?[0-9]+", val).group(0))
            else:
                out[key] = val
    return out


CREDENTIAL_PATTERNS = [
    re.compile(r'(?:api[_-]?key|apikey)\s*[:=]\s*["\']?([A-Za-z0-9_\-]{8,})["\']?', re.IGNORECASE),
    re.compile(r'(?:token|auth[_-]?token|access[_-]?token)\s*[:=]\s*["\']?([A-Za-z0-9_\-\.]{8,})["\']?', re.IGNORECASE),
    re.compile(r'(?:password|passwd|pass|secret)\s*[:=]\s*["\']?([^\s"\']{4,})["\']?', re.IGNORECASE),
    re.compile(r'(?:ha[_-]?token|home[_-]?assistant[_-]?token)\s*[:=]\s*["\']?([A-Za-z0-9_\-\.]{8,})["\']?', re.IGNORECASE),
    re.compile(r'(?:abs[_-]?api[_-]?key|audiobookshelf[_-]?key)\s*[:=]\s*["\']?([A-Za-z0-9_\-]{8,})["\']?', re.IGNORECASE),
    re.compile(r'(?:github[_-]?token|gitlab[_-]?token|git[_-]?token)\s*[:=]\s*["\']?([A-Za-z0-9_\-]{8,})["\']?', re.IGNORECASE),
    re.compile(r'(?:nextcloud[_-]?pass|nc[_-]?pass)\s*[:=]\s*["\']?([^\s"\']{4,})["\']?', re.IGNORECASE),
    re.compile(r'(?<!\w)token=([A-Za-z0-9_\-\.]{8,})', re.IGNORECASE),
    re.compile(r'Bearer\s+([A-Za-z0-9._\-]+)', re.IGNORECASE),
    re.compile(r'(ghp_[A-Za-z0-9]+)'),
    re.compile(r'(glpat-[A-Za-z0-9\-_]+)'),
    re.compile(r'(github_pat_[A-Za-z0-9_]+)'),
]

CREDENTIAL_KEYS = {
    "api_key", "apikey", "token", "auth_token", "access_token",
    "password", "passwd", "pass", "secret",
    "ha_token", "home_assistant_token",
    "abs_api_key", "audiobookshelf_key",
    "github_token", "gitlab_token", "git_token",
    "nextcloud_pass", "nc_pass",
    "abs_url", "audiobookshelf_url",
}

THINKING_PATTERNS = [
    re.compile(r'<think>.*?</think>', re.DOTALL),
    re.compile(r'<thinking>.*?</thinking>', re.DOTALL),
]

# Tool actions that operate INSIDE a workspace. When no workspace is assigned yet
# (a project mission), every one of these must be blocked until Raven acquires a
# dedicated workspace via WorkspaceCreateRequest; otherwise it would silently
# operate in the Default Workspace / WORKSPACE_ROOT.
WORKSPACE_TOOL_ACTIONS = {
    "workspacefilereadrequest", "workspacefilewriterequest",
    "workspacefilepatchrequest", "workspaceshellrequest",
    "workspacesearchrequest", "workspacelistrequest",
    "workspacelintrequest",
    "gitoperationrequest", "workspacebootstraprequest",
    "workspacesettingsupdaterequest", "workspaceportexposerequest",
}


def _has_valid_workspace_id(value: object) -> bool:
    """True only for a non-empty, non-whitespace workspace id.

    A blank/whitespace id (``""``, ``"   "``, ``None``) must be treated as
    "unassigned": the execution service rejects it with a 400
    ("No workspace_id provided"), so the agent-loop guard must catch it before
    the request is sent.
    """
    return bool(value is not None and str(value).strip())


# The static batching example the model is shown when it should plan ahead.
_BATCH_EXAMPLE = (
    "```json\n"
    '[ {"@type": "WorkspaceFileWriteRequest", "file_path": "a.py", "content": "..."}, '
    '{"@type": "WorkspaceFileWriteRequest", "file_path": "b.py", "content": "..."}, '
    '{"@type": "WorkspaceShellRequest", "command": "python -m pytest -q"} ]\n'
    "```"
)


# Statuses the pipeline treats as a failure: the model should diagnose, not retry.
_FAILURE_STATUSES = ("ERROR", "FAILURE", "FAILED", "LINT_ERRORS", "REFUSED")


def is_tool_failure(exec_data: object) -> bool:
    """Return True when *exec_data* represents a failure the pipeline should
    treat as a hard stop for the current step (diagnose, don't retry)."""
    if not isinstance(exec_data, dict):
        return False
    status = str(exec_data.get("status") or "").strip().upper()
    if status in _FAILURE_STATUSES:
        return True
    detail = exec_data.get("detail")
    if isinstance(detail, dict):
        rc = detail.get("returncode")
        if isinstance(rc, int) and not isinstance(rc, bool) and rc != 0:
            return True
    return False


_WEB_READ_ACTIONS = frozenset({"webreadrequest", "webscraperequest", "webscraperrequest"})
#: Only external web lookups are deduped. Workspace, git and shell reads must
#: keep working: a code mission legitimately reads, edits, and re-reads a file.
_REPEATABLE_WEB_ACTIONS = frozenset(
    {"webreadrequest", "webscraperequest", "webscraperrequest", "websearchrequest"}
)
_SIGNATURE_KEYS = ("url", "urls", "query", "file_path", "relative_path", "path", "command")
_PAGINATION_SIGNATURE_KEYS = ("offset_lines", "limit_lines", "start_line", "end_line", "offset", "limit")


def _call_payload(call: object) -> dict:
    """The payload of a batched call, whether nested or flattened."""
    if not isinstance(call, dict):
        return {}
    payload = call.get("payload")
    if isinstance(payload, dict):
        return payload
    return {key: value for key, value in call.items() if key not in ("action", "@type", "payload")}


def read_only_signature(call: object) -> str:
    """A normalized identity for a read-only call, used to stop repeat fetches.

    Action plus the resource it addresses (URL, query, path, command), lowercased
    and whitespace-collapsed, so the same read in a different wrapper matches.
    """
    payload = _call_payload(call)
    action = _normalized_action(call) or "?"
    bits: list[str] = []
    for key in _SIGNATURE_KEYS:
        value = payload.get(key)
        if value is None or value == "" or value == []:
            continue
        if isinstance(value, (dict, list, tuple)):
            value = json.dumps(value, sort_keys=True, default=str)
        bits.append(f"{key}={value}")
    for key in _PAGINATION_SIGNATURE_KEYS:
        value = payload.get(key)
        if value is None:
            continue
        bits.append(f"{key}={value}")
    target_workspace_id = payload.get("target_workspace_id")
    if target_workspace_id:
        bits.append(f"target_workspace_id={target_workspace_id}")
    sub_action = payload.get("sub_action") or payload.get("action")
    if sub_action and str(sub_action).lower() != action:
        bits.append(f"sub_action={str(sub_action).lower()}")
    if not bits:
        bits.append(json.dumps(payload, sort_keys=True, default=str))
    signature = " | ".join([action, *bits])
    return re.sub(r"\s+", " ", signature).strip().lower()[:1000]


def _payload_urls(payload: object) -> list[str]:
    """Every http(s) URL a read-only payload asks to fetch."""
    urls: list[str] = []

    def add(value: object) -> None:
        if isinstance(value, str):
            candidate = value.strip()
            if candidate.lower().startswith(("http://", "https://")):
                urls.append(candidate)
        elif isinstance(value, (list, tuple)):
            for item in value:
                add(item)
        elif isinstance(value, dict):
            for item in value.values():
                add(item)

    if isinstance(payload, dict):
        for key in ("url", "urls", "query", "source", "sources"):
            add(payload.get(key))
    return list(dict.fromkeys(urls))


def _source_completeness(detail: dict, has_full: bool, text: str) -> tuple[bool, int | None]:
    """Whether the text to persist is the whole fetch, and its reported size.

    A result with ``full_content`` saved that full text even when the model saw
    a capped slice. A result without it and marked truncated saved only a slice.
    """
    if has_full or detail.get("truncated") is not True:
        return True, len(text)
    reported = detail.get("full_chars")
    if reported is None:
        reported = detail.get("total_chars")
    try:
        full_chars = int(reported) if reported is not None else None
    except (TypeError, ValueError):
        full_chars = None
    return False, full_chars


def _remember_persisted_source(
    persisted: list[dict] | None,
    url: str,
    text: str,
    *,
    resolved_url: str = "",
    aliases: Iterable[str] = (),
    complete: bool = True,
    full_chars: int | None = None,
) -> None:
    """Queue a fetched source for workspace persistence under ``.sources/``."""
    if persisted is None:
        return
    key = normalize_url(url) or str(url or "").strip()
    if not key:
        return
    clean_aliases = [normalize_url(alias) or str(alias).strip() for alias in aliases]
    persisted.append(
        {
            "source": key,
            "text": text,
            "resolved_url": normalize_url(resolved_url) or key,
            "aliases": list(dict.fromkeys(a for a in clean_aliases if a and a != key)),
            "complete": bool(complete),
            "full_chars": full_chars,
        }
    )


def record_fetched_sources(
    exec_data: object,
    action: object,
    payload: object,
    sources: dict[str, str],
    dead_urls: set[str] | None = None,
    dead_originals: dict[str, str] | None = None,
    resolved_urls: dict[str, str] | None = None,
    persisted: list[dict] | None = None,
) -> list[dict]:
    """Remember what a WebRead/WebScrape call actually fetched (or that it 404'd).

    When ``persisted`` is supplied, every successful source is also queued there
    (``{source, text, resolved_url, aliases}``) so the caller can write it to the
    mission workspace and make it quotable after a restart.
    """
    queued: list[dict] = persisted if persisted is not None else []
    action_name = str(action or "").strip().lower()
    if action_name not in _WEB_READ_ACTIONS:
        return queued
    urls = _payload_urls(payload)
    if not urls or not isinstance(exec_data, dict):
        return queued

    detail = exec_data.get("detail")
    detail = detail if isinstance(detail, dict) else {}
    message = str(exec_data.get("message") or "")
    status = str(exec_data.get("status") or "").strip().upper()
    http_status = detail.get("http_status")
    lowered_message = message.lower()
    dead = (
        http_status in (404, 410)
        or (detail.get("dead_page") is True and http_status is None)
        or "url not found (404)" in lowered_message
        or "url not found (410)" in lowered_message
    )
    if dead:
        for url in urls:
            key = normalize_url(url)
            # A URL that auto-resolved to a working one is not dead, even if a
            # stale 404 for it arrives later.
            if resolved_urls is not None and key in resolved_urls:
                continue
            record_dead_source(sources, url)
            if dead_urls is not None:
                dead_urls.add(key)
            if dead_originals is not None and key:
                dead_originals.setdefault(key, url)
        return queued
    if status not in ("SUCCESS", "OK", "PARTIAL") or is_tool_failure(exec_data):
        return queued

    # full_content holds the untruncated file for persistence; content is the
    # model-visible slice capped at WEB_READ_MAX_CHARS. Persist the full version
    # so every fetched byte survives even when the model only saw the head.
    full_content = detail.get("full_content")
    has_full = isinstance(full_content, str) and bool(full_content)
    text = full_content if has_full else (
        detail.get("content") or detail.get("stdout")
    )
    if not isinstance(text, str) or not text:
        text = json.dumps(detail, default=str) if detail else message
    complete, full_chars = _source_completeness(detail, has_full, text)

    resolved = detail.get("resolved_url")
    if isinstance(resolved, str) and resolved.strip():
        requested = detail.get("requested_url")
        if not isinstance(requested, str) or not requested.strip():
            requested = urls[0]
        # The resolved URL is the real fetched source; the requested URL is an
        # alias so the report may cite either spelling.
        stored = record_source(sources, resolved, text)
        record_url_alias(sources, requested, resolved)
        if stored is not None:
            _remember_persisted_source(
                persisted,
                resolved,
                stored,
                resolved_url=resolved,
                aliases=(requested, *urls),
                complete=complete,
                full_chars=full_chars,
            )
        if resolved_urls is not None:
            for url in (requested, *urls):
                key = normalize_url(url)
                if key:
                    resolved_urls[key] = resolved
        return queued

    for url in urls:
        stored = record_source(sources, url, text)
        if stored is not None:
            _remember_persisted_source(
                persisted, url, stored, complete=complete, full_chars=full_chars
            )
    return queued


def _source_slug(value: object, default: str = "item") -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", str(value or "").strip().lower()).strip("-")
    return slug or default


def _calibre_source_key(args: Mapping[str, Any], detail: Mapping[str, Any] | None = None) -> str | None:
    """The deterministic ``calibre://`` key a ``fetch_text`` call reads into."""
    detail = detail or {}
    raw_action = str(args.get("action") or "").strip().lower()
    if raw_action and raw_action != "calibrerequest":
        verb = raw_action
    else:
        verb = str(
            args.get("sub_action") or args.get("device_action") or raw_action or ""
        ).strip().lower()
    if verb != "fetch_text":
        return None
    book_id = detail.get("book_id") or args.get("book_id")
    if book_id is None or str(book_id).strip() == "":
        label = str(detail.get("title") or args.get("title") or args.get("query") or "").strip()
        if not label:
            return None
        book_id = _source_slug(label, default="book")
    key = f"calibre://book/{book_id}"
    chapter = detail.get("chapter") or args.get("chapter")
    if isinstance(chapter, dict):
        which = chapter.get("number") or chapter.get("title") or chapter.get("index")
        if which is not None and str(which).strip():
            label = _source_slug(which, default="chapter")
            part = chapter.get("part") or args.get("part") or 1
            key = f"{key}/chapter/{label}/part/{part}"
    elif chapter is not None and str(chapter).strip():
        label = _source_slug(chapter, default="chapter")
        part = detail.get("part") or args.get("part") or 1
        key = f"{key}/chapter/{label}/part/{part}"
    return key


def record_calibre_fetch_text(
    exec_data: object,
    action: object,
    payload: object,
    sources: dict[str, str],
    persisted: list[dict] | None = None,
) -> list[dict]:
    """Remember Calibre ``fetch_text`` output as a quotable source.

    Calibre prepends a human header ending in ``:\\n\\n``; the persisted file
    holds only the fetched book/chapter text after it, so its line numbers match
    what the model can cite. The synthetic source key is deterministic, which
    lets a later fetch of the same chapter overwrite the same file.
    """
    queued: list[dict] = persisted if persisted is not None else []
    if str(action or "").strip().lower() != "calibrerequest":
        return queued
    if not isinstance(exec_data, dict):
        return queued
    if str(exec_data.get("status") or "").strip().upper() not in ("SUCCESS", "OK", "PARTIAL"):
        return queued
    if is_tool_failure(exec_data):
        return queued

    detail = exec_data.get("detail")
    detail = detail if isinstance(detail, dict) else {}
    message = str(exec_data.get("message") or "")
    text = message.partition(":\n\n")[2] if ":\n\n" in message else message
    if not text.strip():
        return queued

    args = payload if isinstance(payload, dict) else {}
    key = _calibre_source_key(args, detail)
    if not key:
        return queued

    stored = record_source(sources, key, text)
    if stored is not None:
        _remember_persisted_source(persisted, key, stored)
    return queued


def _bible_source_key(args: Mapping[str, Any], detail: Mapping[str, Any] | None = None) -> str | None:
    """The deterministic ``bible://`` key a BibleRequest reads into, if any."""
    detail = detail or {}
    raw_action = str(args.get("action") or "").strip().lower()
    if raw_action and raw_action != "biblerequest":
        verb = raw_action
    else:
        verb = str(
            args.get("sub_action") or args.get("device_action") or raw_action or ""
        ).strip().lower()
    if verb == "read":
        version = _source_slug(detail.get("version") or args.get("version"), default="default")
        ref = detail.get("ref") or args.get("ref") or args.get("reference") or ""
        ref_slug = _source_slug(ref, default="")
        return f"bible://{version}/{ref_slug}" if ref_slug else None
    if verb == "study_notes":
        edition = _source_slug(
            detail.get("edition") or detail.get("version")
            or args.get("edition") or args.get("version"),
            default="default",
        )
        ref = detail.get("ref") or args.get("ref") or args.get("reference") or ""
        ref_slug = _source_slug(ref, default="")
        return f"bible://study-notes/{edition}/{ref_slug}" if ref_slug else None
    if verb == "votd":
        version = _source_slug(detail.get("version") or args.get("version"), default="default")
        day = detail.get("day") or args.get("day") or "today"
        return f"bible://votd/{version}/{_source_slug(day, default='today')}"
    if verb == "search":
        version = _source_slug(detail.get("version") or args.get("version"), default="default")
        query = detail.get("q") or detail.get("query") or args.get("q") or args.get("query") or ""
        query_slug = _source_slug(query, default="")
        return f"bible://search/{version}/{query_slug}" if query_slug else None
    return None


def record_bible_source(
    exec_data: object,
    action: object,
    payload: object,
    sources: dict[str, str],
    persisted: list[dict] | None = None,
) -> list[dict]:
    """Remember a BibleRequest result as a quotable source.

    Study-note, verse-of-the-day, read, and search results carry their own
    deterministic ``bible://`` key so a report can cite what the mission
    actually read.
    """
    queued: list[dict] = persisted if persisted is not None else []
    if str(action or "").strip().lower() != "biblerequest":
        return queued
    if not isinstance(exec_data, dict):
        return queued
    if str(exec_data.get("status") or "").strip().upper() not in ("SUCCESS", "OK", "PARTIAL"):
        return queued
    if is_tool_failure(exec_data):
        return queued

    detail = exec_data.get("detail")
    detail = detail if isinstance(detail, dict) else {}
    message = str(exec_data.get("message") or "")
    if not message.strip():
        return queued
    args = payload if isinstance(payload, dict) else {}
    passages = detail.get("passages")
    if isinstance(passages, dict) and passages:
        default_version = _source_slug(
            detail.get("version") or args.get("version"), default="default"
        )
        for req_ref, entry in passages.items():
            if not isinstance(entry, dict) or entry.get("error"):
                continue
            passage_text = str(entry.get("text") or "").strip()
            if not passage_text:
                continue
            ver = _source_slug(entry.get("version") or default_version, default="default")
            ref_slug = _source_slug(entry.get("reference") or req_ref, default="")
            if not ref_slug:
                continue
            key = f"bible://{ver}/{ref_slug}"
            stored = record_source(sources, key, passage_text)
            if stored is not None:
                _remember_persisted_source(persisted, key, stored)
        return queued
    key = _bible_source_key(args, detail)
    if not key:
        return queued

    stored = record_source(sources, key, message)
    if stored is not None:
        _remember_persisted_source(persisted, key, stored)
    return queued


#: How much of a saved source to include when a repeat fetch is answered locally.
SOURCE_REUSE_VIEW_CHARS = 4000
#: Read-only tools whose fetched text is kept in the mission source store.
_SOURCE_REUSE_ACTIONS = frozenset(
    {"webreadrequest", "webscraperequest", "webscraperrequest", "biblerequest", "calibrerequest"}
)


def source_keys_for_call(
    action: object,
    payload: object,
    exec_data: object = None,
) -> list[str]:
    """Source-store keys a read-only fetch call reads (or just read) into."""
    action_name = str(action or "").strip().lower()
    args = payload if isinstance(payload, dict) else {}
    detail = {}
    if isinstance(exec_data, dict) and isinstance(exec_data.get("detail"), dict):
        detail = exec_data["detail"]
    keys: list[str] = []
    if action_name == "biblerequest":
        key = _bible_source_key(args, detail)
        if key:
            keys.append(key)
    elif action_name == "calibrerequest":
        key = _calibre_source_key(args, detail)
        if key:
            keys.append(key)
    elif action_name in _WEB_READ_ACTIONS:
        keys.extend(_payload_urls(args))
        resolved = detail.get("resolved_url")
        if isinstance(resolved, str) and resolved.strip():
            keys.append(resolved)
    normalized = [normalize_url(key) for key in keys]
    return list(dict.fromkeys(key for key in normalized if key))


def source_reuse_result(
    action: object,
    payload: object,
    sources: Mapping[str, str] | None,
    *,
    source_files: Mapping[str, str] | None = None,
    steps: Mapping[str, int] | None = None,
    resolved_urls: Mapping[str, str] | None = None,
    refresh: bool = False,
) -> dict | None:
    """Answer an identical repeat fetch from the mission source store, or None.

    The saved copy is returned (truncated, with its ``.sources`` path) instead of
    calling the service again. ``refresh``/``force_refresh`` in the payload asks
    for a genuinely fresh fetch when a tool supports it.
    """
    args = payload if isinstance(payload, dict) else {}
    if refresh or args.get("refresh") or args.get("force_refresh"):
        return None
    keys = source_keys_for_call(action, args)
    if resolved_urls:
        for key in list(keys):
            target = resolved_urls.get(key)
            target_key = normalize_url(target) if target else ""
            if target_key:
                keys.append(target_key)
    store = sources if isinstance(sources, Mapping) else {}
    files = source_files if isinstance(source_files, Mapping) else {}
    for key in dict.fromkeys(keys):
        stored = store.get(key)
        if not isinstance(stored, str) or not stored.strip():
            continue
        if is_dead_source(stored) or is_alias_source(stored):
            continue
        file_path = str(files.get(key) or source_store.source_path(key))
        step = (steps or {}).get(key)
        when = f"step {step}" if step is not None else "earlier this mission"
        view = stored
        if len(view) > SOURCE_REUSE_VIEW_CHARS:
            view = view[:SOURCE_REUSE_VIEW_CHARS].rstrip() + (
                "\n...[truncated; read the saved file for the rest]"
            )
        return {
            "action": str(action),
            "status": "SUCCESS",
            "message": (
                f"Already fetched at {when}; saved at {file_path}. Use this saved "
                f"copy instead of fetching it again.\n\n{view}"
            ),
            "detail": {
                "reused_source": True,
                "source": key,
                "saved_to": file_path,
                "first_step": step,
            },
        }
    return None


def sources_ledger(
    sources: Mapping[str, str] | None,
    source_files: Mapping[str, str] | None = None,
    *,
    limit: int = 40,
) -> str:
    """A compact "what we already have and where" list for compressed context.

    Compression summarizes older steps away. Without this ledger the model no
    longer sees that it fetched nine passages and re-fetches them; one line per
    source keeps the saved material addressable across compressions.
    """
    store = sources if isinstance(sources, Mapping) else {}
    files = source_files if isinstance(source_files, Mapping) else {}
    lines: list[str] = []
    for key, value in store.items():
        if key == MISSION_SOURCE_KEY:
            continue
        if not isinstance(value, str) or not value.strip():
            continue
        if is_dead_source(value) or is_alias_source(value):
            continue
        file_path = str(files.get(key) or source_store.source_path(key))
        lines.append(f"  - {key} -> {file_path}")
    if not lines:
        return ""
    if len(lines) > limit:
        remaining = len(lines) - limit
        lines = [
            *lines[:limit],
            f"  - ... and {remaining} more (see {source_store.INDEX_PATH})",
        ]
    return "\n".join(
        ["Sources already fetched (reuse these saved copies; do not fetch them again):", *lines]
    )


CONTEXT_COMPRESS_THRESHOLD = 3000  # chars before action-log compression
CONTEXT_KEEP_RECENT = 6  # number of recent entries kept in full


def compress_action_log(
    entries: Iterable[str],
    *,
    sources: Mapping[str, str] | None = None,
    source_files: Mapping[str, str] | None = None,
    threshold: int = CONTEXT_COMPRESS_THRESHOLD,
    keep_recent: int = CONTEXT_KEEP_RECENT,
) -> tuple[str, str]:
    """Compress older action-log entries into a summary plus recent entries.

    Returns ``(summary, recent_joined)``; ``("", full_log)`` when the log is
    still short. The summary carries a "Sources already fetched" ledger so a
    compressed conversation never loses track of the material it saved.
    """
    log_entries = list(entries)
    full_log = "\n".join(log_entries)
    if len(full_log) <= threshold:
        return "", full_log
    older = log_entries[:-keep_recent] if keep_recent else log_entries
    recent = log_entries[-keep_recent:] if keep_recent else []
    actions_seen: dict[str, int] = {}
    for entry in older:
        if ": " in entry:
            action_part = entry.split(": ", 1)[1].split(" ->")[0].strip()
            actions_seen[action_part] = actions_seen.get(action_part, 0) + 1
    summary_parts = [f"Earlier steps ({len(older)} iterations completed):"]
    for action, count in sorted(actions_seen.items(), key=lambda x: -x[1]):
        summary_parts.append(f"  - {action}: {count}x")
    ledger = sources_ledger(sources, source_files)
    if ledger:
        summary_parts.extend(["", ledger])
    return "\n".join(summary_parts), "\n".join(recent)


def _compact_unchanged_workspace_read(
    exec_data: object,
    cache: dict[str, dict[str, Any]],
    step: int,
) -> Any:
    """Replace an unchanged same-file re-read with a short note plus pointer.

    A mission that reads the same unchanged file again and again should not get
    another full re-read in context. If the content is identical to the last read
    of the same path and window, return a compact "unchanged since step N" note
    while keeping the content pointer. If the file changed, keep the real read.
    """
    if not isinstance(exec_data, dict):
        return exec_data
    detail = exec_data.get("detail")
    if not isinstance(detail, dict):
        return exec_data
    path = str(detail.get("path") or "").strip()
    content = detail.get("content")
    if not path or not isinstance(content, str):
        return exec_data
    key = path.replace("\\", "/").strip("/").lower()
    content_hash = hashlib.sha256(content.encode("utf-8", errors="replace")).hexdigest()
    start = detail.get("start_line")
    end = detail.get("end_line")
    total = detail.get("total_lines")
    cached = cache.get(key)
    if (
        cached
        and cached.get("hash") == content_hash
        and cached.get("start") == start
        and cached.get("end") == end
    ):
        prev_step = int(cached.get("step") or step)
        note = (
            f"File {path} unchanged since step {prev_step} "
            f"(lines {start}-{end} of {total}). "
            "Use the content already read; re-read only if you need a different range."
        )
        compact_detail = {k: v for k, v in detail.items() if k != "content"}
        compact_detail["unchanged_since_step"] = prev_step
        compact_detail["note"] = note
        compact_detail["content_sha256"] = content_hash[:12]
        compacted = dict(exec_data)
        compacted["message"] = note
        compacted["detail"] = compact_detail
        return compacted
    cache[key] = {
        "hash": content_hash,
        "step": step,
        "start": start,
        "end": end,
        "total": total,
    }
    return exec_data


def record_workspace_read_sources(
    exec_data: object,
    action: object,
    payload: object,
    sources: dict[str, str],
    persisted: list[dict] | None = None,
    clone_records: list[repo_clone_sources.CloneRecord] | None = None,
) -> list[dict]:
    """Remember the exact lines a workspace/sandbox read displayed.

    A file read or a shell read such as ``sed -n 'A,Bp' FILE`` is evidence for
    those lines alone. Unshown lines are recorded as placeholders so the
    citation gate can tell a read from a full fetch.

    When *clone_records* is supplied, a shell command that clones a repository
    records the clone URL as a fetched source, and reads under the clone
    directory gain GitHub blob/raw URL aliases pointing at their read window.
    """

    queued: list[dict] = persisted if persisted is not None else []
    if not isinstance(exec_data, dict) or is_tool_failure(exec_data):
        return queued
    if str(exec_data.get("status") or "").strip().upper() not in ("SUCCESS", "OK", "PARTIAL"):
        return queued
    detail = exec_data.get("detail")
    if not isinstance(detail, dict):
        return queued
    name = str(action or "").strip().lower()
    path_keys: list[str] = []
    if name == "workspacefilereadrequest":
        key = workspace_read_sources.record_workspace_file_read(sources, payload, detail, queued)
        if key:
            path_keys = [key]
    elif name == "workspaceshellrequest":
        path_keys = workspace_read_sources.record_workspace_shell_read(
            sources, payload, detail, queued
        )
        if clone_records is not None and isinstance(payload, Mapping):
            command = payload.get("command")
            record = parse_git_clone(command)
            if record is not None:
                clone_records.append(record)
                register_clone_source(
                    sources, record, command_text=str(command), persisted=queued
                )
            checkout = parse_git_checkout(
                command, detail.get("cwd") or payload.get("cwd")
            )
            if checkout is not None:
                clone_records[:] = update_clone_refs(clone_records, checkout)
    if clone_records:
        remap_read_paths_after_clone(sources, clone_records, path_keys, persisted=queued)
    return queued


def record_workspace_browse_source(
    sources: dict[str, str],
    target_workspace_id: str,
    file_path: str,
    content: str | None,
    persisted: list[dict] | None = None,
) -> str | None:
    """Record a cross-workspace read as a citable workspace:// source."""
    clean_path = str(file_path or "").strip().replace("\\", "/")
    while clean_path.startswith("./"):
        clean_path = clean_path[2:]
    clean_path = clean_path.lstrip("/")
    ws = str(target_workspace_id or "").strip()
    if not ws or not clean_path:
        return None
    uri = f"workspace://{ws}/{clean_path}"
    stored = record_source(sources, uri, content)
    if stored is None:
        return None
    if persisted is not None:
        persisted.append({"url": uri, "text": stored})
    # Alias the plain path only when unambiguous across recorded sources (using alias, not duplicate full text).
    path_key = clean_path.lower()
    matching = [
        k for k in sources
        if k != uri and (k.lower().endswith("/" + path_key) or k.lower() == path_key)
    ]
    if not matching:
        record_url_alias(sources, clean_path, uri)
    return uri


def merge_verified_citations(
    previous: dict[str, frozenset[str]],
    current: dict[str, frozenset[str]],
) -> dict[str, frozenset[str]]:
    """Union citation evidence per heading so an earlier verified section is never lost."""
    merged: dict[str, set[str]] = {
        heading: set(citations) for heading, citations in previous.items()
    }
    for heading, citations in current.items():
        merged.setdefault(heading, set()).update(citations)
    return {heading: frozenset(citations) for heading, citations in merged.items()}


async def _workspace_read_raw(
    workspace_id: str | None,
    relative_path: str,
    user_context: Mapping[str, Any] | None,
    *,
    max_bytes: int = MAX_SOURCE_BYTES + 10000,
    quiet_not_found: bool = False,
) -> str | None:
    """Read one workspace file through the runtime's normal permission path.

    The workspace runtime's ``FileReadRequest`` accepts at most 512 KB, so the
    gateway clamps before sending. The runtime logs the clamp; the gateway logs a
    warning on any non-200 response so a silent truncation is visible in telemetry.
    """
    if not workspace_id:
        return None
    try:
        async with shared_http_client() as client:
            # Clamp to the runtime's FileReadRequest ``le`` bound (512000).
            clamped = min(max_bytes, 512000)
            if clamped < max_bytes:
                log.warning(
                    f"[AgentLoop] Clamped max_bytes {max_bytes} -> {clamped} "
                    f"for {relative_path} to fit runtime FileReadRequest limit"
                )
            resp = await client.post(
                f"{WORKSPACE_RUNTIME_SVC}/files/read",
                json={
                    "workspace_id": workspace_id,
                    "relative_path": relative_path,
                    "max_bytes": clamped,
                    "user_context": dict(user_context or {}),
                },
                headers={"X-Internal-Secret": INTERNAL_SECRET},
                timeout=aiohttp.ClientTimeout(total=20.0),
            )
            if resp.status != 200:
                if resp.status == 404 and quiet_not_found:
                    log.debug(
                        f"[AgentLoop] Could not read persisted source {relative_path}: HTTP {resp.status}"
                    )
                else:
                    log.warning(
                        f"[AgentLoop] Could not read persisted source {relative_path}: HTTP {resp.status}"
                    )
                return None
            body = await resp.json(content_type=None)
            if isinstance(body, dict) and isinstance(body.get("content"), str):
                return body["content"]
    except Exception as exc:
        log.warning(f"[AgentLoop] Could not read persisted source {relative_path}: {exc}")
    return None


async def _workspace_write_raw(
    workspace_id: str | None,
    relative_path: str,
    content: str,
    user_context: Mapping[str, Any] | None,
) -> bool:
    """Write one workspace file through the runtime's normal permission path."""
    if not workspace_id:
        return False
    try:
        async with shared_http_client() as client:
            resp = await client.post(
                f"{WORKSPACE_RUNTIME_SVC}/files/write",
                json={
                    "workspace_id": workspace_id,
                    "relative_path": relative_path,
                    "content": content,
                    "create_parents": True,
                    "user_context": dict(user_context or {}),
                },
                headers={"X-Internal-Secret": INTERNAL_SECRET},
                timeout=aiohttp.ClientTimeout(total=30.0),
            )
            if resp.status == 200:
                return True
            log.warning(f"[AgentLoop] Could not persist {relative_path}: HTTP {resp.status}")
    except Exception as exc:
        log.warning(f"[AgentLoop] Could not persist {relative_path}: {exc}")
    return False


async def persist_source_records(
    workspace_id: str | None,
    records: Iterable[dict],
    user_context: Mapping[str, Any] | None,
) -> dict[str, str]:
    """Write fetched sources + ``.sources/index.json`` into the workspace.

    Returns ``{canonical_url: relative_file}`` for the current mission. Skipped
    silently when the mission has no workspace (the in-memory store still works
    for the current process).
    """
    items = [record for record in records if isinstance(record, dict)]
    if not workspace_id or not items:
        return {}
    index = source_store.load_index(
        await _workspace_read_raw(
            workspace_id, source_store.INDEX_PATH, user_context, quiet_not_found=True
        )
    )
    files: dict[str, str] = {}
    for record in items:
        key = str(record.get("source") or "").strip()
        text = record.get("text")
        if not key or not isinstance(text, str):
            continue
        entry = source_store.source_record(
            key,
            text,
            resolved_url=str(record.get("resolved_url") or key),
            aliases=record.get("aliases") or (),
            complete=bool(record.get("complete", True)),
            full_chars=record.get("full_chars"),
        )
        if not await _workspace_write_raw(workspace_id, entry["file"], entry["text"], user_context):
            continue
        source_store.upsert_index(index, entry)
        files[key] = entry["file"]

    if not files:
        return {}
    if not await _workspace_write_raw(
        workspace_id, source_store.INDEX_PATH, source_store.index_text(index), user_context
    ):
        return {}
    await _workspace_write_raw(
        workspace_id, source_store.GITIGNORE_PATH, source_store.SOURCE_GITIGNORE, user_context
    )
    # Also make the ignore visible to a repo-level `git add .`; a nested
    # .sources/.gitignore protects against staging the sources themselves.
    # Only touch a root .gitignore when there is already one or the workspace is
    # a git repo: creating it earlier would suppress the default .gitignore that
    # GitOperationRequest seeds when a code mission initializes its repo.
    existing_ignore = await _workspace_read_raw(
        workspace_id, ".gitignore", user_context, quiet_not_found=True
    )
    if existing_ignore is None:
        repo_head = await _workspace_read_raw(
            workspace_id, ".git/HEAD", user_context, max_bytes=4096, quiet_not_found=True
        )
        if repo_head is None:
            return files
        existing_ignore = ""
    updated_ignore = source_store.ensure_gitignore(existing_ignore or "")
    if updated_ignore != (existing_ignore or ""):
        await _workspace_write_raw(workspace_id, ".gitignore", updated_ignore, user_context)
    return files


async def restore_sources_from_workspace(
    workspace_id: str | None,
    sources: dict[str, str],
    user_context: Mapping[str, Any] | None,
) -> dict[str, str]:
    """Rebuild the in-memory source store from ``.sources/index.json``.

    A gateway restart or resumed mission starts with an empty store. Re-reading
    the persisted files restores the citation gate, SourceQuoteRequest, and any
    later report verification. Returns ``{canonical_url: relative_file}``.
    """
    if not workspace_id:
        return {}
    index = source_store.load_index(
        await _workspace_read_raw(
            workspace_id, source_store.INDEX_PATH, user_context, quiet_not_found=True
        )
    )
    files: dict[str, str] = {}
    for key, record in index.items():
        file_path = str(record.get("file") or source_store.source_path(key))
        text = await _workspace_read_raw(workspace_id, file_path, user_context)
        if text is None:
            continue
        if key == MISSION_SOURCE_KEY:
            record_mission_source(sources, text)
        else:
            record_source(sources, key, text)
            resolved = str(record.get("resolved_url") or key)
            if resolved and resolved != key:
                record_source(sources, resolved, text)
            target = resolved or key
            for alias in record.get("aliases") or ():
                if alias:
                    record_url_alias(sources, str(alias), target)
        files[key] = file_path
    return files


def deliverable_entries(entries: Iterable[Any]) -> list[Any]:
    """Drop persisted ``.sources`` files from artifact/listing results."""
    return [entry for entry in entries if not source_store.is_source_entry(entry)]



# ---------------------------------------------------------------- stuck research
#: After this many consecutive research turns with no new useful content, the
#: pipeline tells the model what it has not read yet.
RESEARCH_STUCK_NUDGE_AFTER = 2
#: After this many, research is closed: only workspace work and writing remain.
RESEARCH_CLOSED_AFTER = 4
RESEARCH_CLOSED_MESSAGE = "Research phase closed: write the report from fetched sources"
#: A successful page/file read shorter than this carries no citation-worthy text.
NEW_CONTENT_MIN_CHARS = 200


def is_repeat_or_dead_result(result: object) -> bool:
    """True when a web call produced no new source: repeated or known-dead."""
    if not isinstance(result, dict):
        return False
    detail = result.get("detail")
    if not isinstance(detail, dict):
        return False
    return bool(detail.get("repeated") or detail.get("dead_page"))


def _web_result_content(result: dict) -> str:
    """The readable text a web result carries, from whichever detail key holds it."""
    detail = result.get("detail")
    if isinstance(detail, dict):
        for key in ("content", "formatted_content", "stdout"):
            value = detail.get(key)
            if isinstance(value, str) and value.strip():
                return value
    message = result.get("message")
    return message if isinstance(message, str) else ""


def result_surfaced_urls(result: object) -> list[str]:
    """Every URL a web result makes available, whether or not it is new."""
    if not isinstance(result, dict):
        return []
    detail = result.get("detail")
    if not isinstance(detail, dict):
        return []
    urls: list[str] = []
    url = detail.get("url")
    if isinstance(url, str) and url.strip():
        urls.append(url.strip())
    results = detail.get("results")
    if isinstance(results, list):
        for item in results:
            if not isinstance(item, dict):
                continue
            value = str(item.get("url") or "").strip()
            if value.lower().startswith(("http://", "https://")):
                urls.append(value)
    return list(dict.fromkeys(urls))


def is_new_useful_result(
    result: object,
    seen_urls: Mapping[str, object] | set[str],
    read_urls: set[str] | None = None,
) -> bool:
    """True when a web call returned NEW successful content worth reading.

    A result counts only when it succeeded and produced something unseen: a page
    or file read of a URL whose content was not fetched before (and whose text is
    non-trivial), or a search surfacing at least one URL not seen before. Repeats,
    dead pages, errors and searches whose results are all already-seen URLs are
    "nothing new".
    """
    if not isinstance(result, dict):
        return False
    if str(result.get("status") or "").strip().upper() not in ("SUCCESS", "OK"):
        return False
    if is_tool_failure(result):
        return False
    detail = result.get("detail")
    if not isinstance(detail, dict):
        return False
    if detail.get("repeated") or detail.get("dead_page") or detail.get("research_closed"):
        return False
    surfaced = result_surfaced_urls(result)
    if isinstance(detail.get("results"), list):
        # The new URLs are the useful content of a search.
        return any(normalize_url(url) not in seen_urls for url in surfaced)
    # A read is new only when this URL's CONTENT was not fetched before. Merely
    # having been listed by a search does not make reading it a repeat.
    already_read = seen_urls if read_urls is None else read_urls
    url = detail.get("url") if isinstance(detail.get("url"), str) else ""
    if not url and surfaced:
        url = surfaced[0]
    if not url or normalize_url(url) in already_read:
        return False
    return len(_web_result_content(result).strip()) >= NEW_CONTENT_MIN_CHARS


class ResearchPhaseGuard:
    """Track consecutive research turns that produced no new useful content.

    Pure state machine; the agent loop supplies each turn's web-call results and
    asks :attr:`closed` before dispatching more web work. The guard remembers
    every URL surfaced by a search and every URL whose content was read, so a
    repeat, a dead page, a failed lookup, or a search that only surfaces
    already-seen URLs counts as a fruitless turn. Any real new content resets the
    streak.
    """

    def __init__(
        self,
        *,
        nudge_after: int = RESEARCH_STUCK_NUDGE_AFTER,
        close_after: int = RESEARCH_CLOSED_AFTER,
    ) -> None:
        self.nudge_after = nudge_after
        self.close_after = close_after
        self.consecutive_stuck = 0
        self.closed = False
        self.seen_urls: set[str] = set()
        self.read_urls: set[str] = set()

    def observe(
        self,
        results: Iterable[object],
        seen_urls: set[str] | None = None,
    ) -> int:
        """Record one turn of web-call results; return the new stuck count.

        A turn is stuck when NO result in it produced new successful content. Any
        real success resets the counter (the model is making progress again).
        """
        clean = [result for result in results if isinstance(result, dict)]
        if not clean:
            return self.consecutive_stuck
        seen = self.seen_urls if seen_urls is None else seen_urls
        fresh = any(
            is_new_useful_result(result, seen, self.read_urls) for result in clean
        )
        for result in clean:
            detail = result.get("detail")
            detail = detail if isinstance(detail, dict) else {}
            is_search = isinstance(detail.get("results"), list)
            is_read = (
                not is_search
                and str(result.get("status") or "").strip().upper() in ("SUCCESS", "OK")
                and not is_tool_failure(result)
                and not detail.get("repeated")
                and not detail.get("dead_page")
            )
            for url in result_surfaced_urls(result):
                key = normalize_url(url)
                if not key:
                    continue
                seen.add(key)
                if is_read:
                    self.read_urls.add(key)
        if fresh:
            self.consecutive_stuck = 0
            return 0
        self.consecutive_stuck += 1
        if self.consecutive_stuck >= self.close_after:
            self.closed = True
        return self.consecutive_stuck

    def should_nudge(self) -> bool:
        return not self.closed and self.consecutive_stuck >= self.nudge_after


def search_result_urls(exec_data: object) -> list[str]:
    """Every result URL a WebSearch call surfaced (things the model could read)."""
    if not isinstance(exec_data, dict):
        return []
    detail = exec_data.get("detail")
    if not isinstance(detail, dict):
        return []
    results = detail.get("results")
    if not isinstance(results, list):
        return []
    urls: list[str] = []
    for item in results:
        if isinstance(item, dict):
            url = str(item.get("url") or "").strip()
            if url.lower().startswith(("http://", "https://")) and url not in urls:
                urls.append(url)
    return urls


def record_dead_suggestions(
    exec_data: object,
    payload: object,
    suggestions: dict[str, list[dict]],
) -> None:
    """Keep the "did you mean" URLs a dead-page read returned, keyed by dead URL."""
    if not isinstance(exec_data, dict):
        return
    detail = exec_data.get("detail")
    if not isinstance(detail, dict) or not detail.get("dead_page"):
        return
    found = detail.get("suggestions")
    if not isinstance(found, list) or not found:
        return
    clean = [
        {"url": str(item.get("url")), "reason": str(item.get("reason") or "")}
        for item in found
        if isinstance(item, dict) and item.get("url")
    ]
    if not clean:
        return
    for url in _payload_urls(payload):
        key = normalize_url(url)
        if key:
            suggestions.setdefault(key, clean)


def unread_research_urls(
    candidate_urls: Iterable[str],
    fetched: Mapping[str, str],
    dead_urls: set[str],
    *,
    limit: int = 5,
) -> list[str]:
    """URLs surfaced by search/suggestions that were never actually read."""
    unread: list[str] = []
    seen: set[str] = set()
    for url in candidate_urls:
        key = normalize_url(url)
        if not key or key in fetched or key in dead_urls or key in seen:
            continue
        seen.add(key)
        unread.append(url)
        if len(unread) >= limit:
            break
    return unread


def build_research_redirect_message(
    dead_urls: Mapping[str, list[dict]] | Iterable[str],
    unread_urls: Iterable[str],
    *,
    turns: int = RESEARCH_STUCK_NUDGE_AFTER,
) -> str:
    """The one-shot redirect pushed when research only repeats dead URLs."""
    dead_items = (
        list(dead_urls.items())
        if isinstance(dead_urls, Mapping)
        else [(url, []) for url in dead_urls]
    )

    lines = [
        f"RESEARCH STALL: your last {turns} research turns re-requested URLs that "
        "were already fetched or are dead, and produced NO new source."
    ]
    if dead_items:
        lines.append("")
        lines.append("Dead URLs:")
        for url, suggestions in dead_items[:8]:
            rendered = ""
            clean = [
                item for item in (suggestions or []) if isinstance(item, dict) and item.get("url")
            ]
            if clean:
                rendered = " - Did you mean: " + "; ".join(
                    f"{item['url']}" + (f" ({item['reason']})" if item.get("reason") else "")
                    for item in clean[:3]
                )
            lines.append(f"- {url}{rendered}")
    unread = list(unread_urls)[:5]
    if unread:
        lines.append("")
        lines.append("Unread URLs you have NOT read yet:")
        lines.extend(f"- {url}" for url in unread)
    lines.append("")
    lines.append(
        "Stop re-requesting these. Either read one of the unread URLs above, or "
        "write/finish the report now from the sources you already fetched."
    )
    return "\n".join(lines)


def _persisted_source_note(
    source_files: Mapping[str, str] | None, *, limit: int = 5
) -> str:
    """List persisted source files for a research-closed/refusal message."""
    files = list(dict.fromkeys((source_files or {}).values()))[:limit]
    if not files:
        return ""
    return (
        " Persisted source files: "
        + ", ".join(files)
        + " (SourceQuoteRequest quotes them exactly)."
    )


def research_call_refusal(
    call: object,
    *,
    executed_signatures: Mapping[str, int],
    dead_urls: set[str],
    research_closed: bool,
    pending_signatures: Mapping[str, int] | None = None,
    allow_urls: set[str] | None = None,
    allow_new_url: bool = False,
    resolved_urls: Mapping[str, str] | None = None,
    source_files: Mapping[str, str] | None = None,
) -> dict | None:
    """The synthetic refusal for a web call, or None when it may run.

    Shared by the parallel read-only batch and the single-call dispatch so both
    paths stop identically: closed research, known-dead URLs, repeat signatures.
    ``pending_signatures`` carries same-batch duplicates (claimed, not yet run).

    Closed research is no longer absolute: a URL named in a citation-fix message
    or a "did you mean" suggestion may always be read (``allow_urls``), and the
    caller may grant a small budget of other new URLs (``allow_new_url``). A
    repeated or known-dead URL is still refused first.
    """
    action = _normalized_action(call) if isinstance(call, dict) else ""
    if action not in _REPEATABLE_WEB_ACTIONS:
        return None

    urls = _payload_urls(_call_payload(call))
    dead = [
        url for url in urls
        if dead_urls
        and normalize_url(url) in dead_urls
        and not (resolved_urls and normalize_url(url) in resolved_urls)
    ] if dead_urls else []
    signature = read_only_signature(call)
    prior = executed_signatures.get(signature)
    if prior is None and pending_signatures is not None:
        prior = pending_signatures.get(signature)
    if prior is not None:
        resolved = None
        if resolved_urls:
            for url in urls:
                resolved = resolved_urls.get(normalize_url(url))
                if resolved:
                    break
        if resolved:
            message = (
                f"Already fetched as {resolved} at iteration {prior}; use that "
                "result; do not repeat this call."
            )
        else:
            message = (
                f"Already fetched at iteration {prior}; use the earlier result; "
                "do not repeat this call."
            )
        if dead:
            message += " That URL returned 404; it is dead."
        return {
            "action": action,
            "status": "ERROR",
            "message": message,
            "detail": {"repeated": True, "first_iteration": prior, "dead_page": bool(dead)},
        }
    if dead:
        return {
            "action": action,
            "status": "ERROR",
            "http_status": 404,
            "message": (
                f"This URL already returned 404 and is dead: {dead[0]}. "
                "Do not request it again; read a different source."
            ),
            "detail": {"repeated": True, "dead_page": True},
        }

    if research_closed:
        allowed = {normalize_url(url) for url in (allow_urls or set())}
        if urls and all(normalize_url(url) in allowed for url in urls):
            return None
        if allow_new_url and urls and not any(normalize_url(url) in allowed for url in urls):
            return None
        return {
            "action": action,
            "status": "ERROR",
            "message": f"{RESEARCH_CLOSED_MESSAGE}{_persisted_source_note(source_files)}",
            "detail": {"research_closed": True},
        }
    return None


#: Failures to one external host before further reads to it fail fast.
HOST_FAILURE_LIMIT = 2


def _url_host(url: object) -> str:
    """The lowercased hostname of a URL ("" when it has none)."""
    try:
        parts = urlsplit(str(url or "").strip())
    except ValueError:
        return ""
    return (parts.hostname or "").strip().lower().rstrip(".")


def is_internal_host(host: object) -> bool:
    """Whether a host belongs to the household's own network/services.

    Loopback, private/link-local IPs, single-label service names (docker
    compose aliases such as ``gateway`` or ``homeassistant``) and ``.local`` /
    ``.internal`` names never get the dead-host treatment: a slow local service
    is the household's problem to fix, not a reason to skip its data.
    """
    name = str(host or "").strip().lower().strip("[]").rstrip(".")
    if not name:
        return True
    if name == "localhost" or name.endswith(".localhost"):
        return True
    if name.endswith((".local", ".internal", ".home.arpa", ".lan", ".localdomain")):
        return True
    try:
        address = ipaddress.ip_address(name)
    except ValueError:
        # A name with no dot is an internal single-label service name.
        return "." not in name
    return bool(
        address.is_private
        or address.is_loopback
        or address.is_link_local
        or address.is_reserved
    )


def web_failure_kind(result: object) -> str | None:
    """Classify a web read failure that says the host itself is unhealthy.

    Timeouts, connection/DNS/TLS errors and 5xx responses count against the
    host. A 404/410 is a dead page (handled elsewhere), and a schema/auth error
    says nothing about the host, so neither counts.
    """
    if not isinstance(result, dict):
        return None
    status = str(result.get("status") or "").strip().upper()
    detail = result.get("detail") if isinstance(result.get("detail"), dict) else {}
    http_status = detail.get("http_status")
    if isinstance(http_status, int) and 500 <= http_status <= 599:
        return "server_error"
    if status in ("SUCCESS", "OK", "PARTIAL"):
        return None
    text = " ".join(
        str(value or "")
        for value in (result.get("message"), detail.get("error"), detail.get("exception"))
    ).lower()
    if any(marker in text for marker in ("timeout", "timed out", "time out")):
        return "timeout"
    if any(
        marker in text
        for marker in (
            "connection error", "connection refused", "connection reset",
            "connect error", "net::err_", "econnrefused", "econnreset",
            "enotfound", "getaddrinfo", "name or service not known",
            "could not resolve", "failed to connect", "network is unreachable",
            "no route to host", "ssl error", "certificate verify failed",
        )
    ):
        return "connection"
    return None


class HostHealth:
    """Per-mission web-host health: two failures block further reads to a host."""

    def __init__(self, limit: int = HOST_FAILURE_LIMIT):
        self._limit = max(1, int(limit))
        self._failures: dict[str, int] = {}

    def failures(self, host: object) -> int:
        return self._failures.get(str(host or "").strip().lower(), 0)

    def observe(self, urls: Iterable[str], result: object) -> None:
        """Record one web result; success resets, a host failure counts."""
        hosts = {
            _url_host(url)
            for url in urls
            if _url_host(url) and not is_internal_host(_url_host(url))
        }
        if not hosts:
            return
        kind = web_failure_kind(result)
        status = str((result or {}).get("status") or "").strip().upper() if isinstance(result, dict) else ""
        for host in hosts:
            if kind:
                self._failures[host] = self._failures.get(host, 0) + 1
            elif status in ("SUCCESS", "OK"):
                self._failures.pop(host, None)

    def blocked_host(self, urls: Iterable[str]) -> str | None:
        """The first host in ``urls`` that already failed twice, if any."""
        for url in urls:
            host = _url_host(url)
            if not host or is_internal_host(host):
                continue
            if self._failures.get(host, 0) >= self._limit:
                return host
        return None

    def refusal(self, action: object, host: str) -> dict:
        """The synthetic fail-fast result for a blocked host."""
        return {
            "action": str(action),
            "status": "ERROR",
            "message": (
                f"host {host} failed twice this mission; use another source. "
                "Do not retry this host."
            ),
            "detail": {"host_unhealthy": True, "host": host},
        }


#: Once this much of either budget is spent, a missing deliverable gets an
#: explicit "write it now" instruction on every remaining step.
DELIVERABLE_WRITE_NOW_FRACTION = 0.75


def _step_budget_threshold(max_iterations: int) -> int:
    """The last quarter of the step budget, or five steps, whichever is larger."""
    return max(5, math.ceil(max_iterations * 0.25))


def _deliverable_budget_due(
    iteration: int,
    max_iterations: int,
    seconds_left: float | None,
    seconds_total: float | None,
) -> bool:
    """True once 75% of the step or time budget has been used."""

    used_steps = iteration / max(1, max_iterations)
    if used_steps >= DELIVERABLE_WRITE_NOW_FRACTION:
        return True
    if seconds_left is None or seconds_total is None or seconds_total <= 0:
        return False
    used_time = (float(seconds_total) - float(seconds_left)) / float(seconds_total)
    return used_time >= DELIVERABLE_WRITE_NOW_FRACTION


def _time_budget_threshold(seconds_total: float | None) -> float:
    """The last quarter of the clock, or five minutes, whichever is larger."""
    return 300.0 if seconds_total is None else max(300.0, 0.25 * seconds_total)


def _time_budget_low(seconds_left: float | None, seconds_total: float | None) -> bool:
    """True when the clock, rather than the step count, is nearly spent."""
    return seconds_left is not None and seconds_left <= _time_budget_threshold(seconds_total)


def step_budget_notice(
    iteration: int,
    max_iterations: int,
    remaining_work: list[str],
    seconds_left: float | None = None,
    seconds_total: float | None = None,
    missing_deliverables: Iterable[str] = (),
) -> str | None:
    """Countdown of whichever budget is about to run out: steps or clock.

    ``iteration`` is 1-based (as in AgentLoop's logs), so ``left`` counts the
    steps still available after the current one. Nothing is returned until the
    last quarter of the step budget (or the last five steps, whichever is
    larger) or the last quarter of the clock (or five minutes, whichever is
    larger). When the clock is the binding budget the notice names the minutes
    left as well as the steps. Short ``remaining_work`` labels let the model see
    what is actually missing; a pure function keeps the wording unit-testable.
    Once three quarters of a budget is gone, a named deliverable that still does
    not exist gets an unambiguous instruction to write it immediately.
    """
    left = max_iterations - iteration
    time_low = _time_budget_low(seconds_left, seconds_total)
    if left > _step_budget_threshold(max_iterations) and not time_low:
        return None
    if time_low:
        minutes = max(1, math.floor(max(0.0, float(seconds_left)) / 60))
        parts = [f"BUDGET: about {minutes} minutes and {left} steps left."]
    else:
        parts = [f"STEP BUDGET: {left} of {max_iterations} steps left."]
    if remaining_work:
        parts.append(
            "Still to do: "
            + "; ".join(remaining_work)
            + ". Write it now with WorkspaceFileWriteRequest (or the tool that produces it); "
            "stop gathering more material unless a missing fact blocks it."
        )
    missing = [str(path).strip() for path in missing_deliverables if str(path).strip()]
    if missing and _deliverable_budget_due(
        iteration, max_iterations, seconds_left, seconds_total
    ):
        for path in missing:
            parts.append(
                f"Write {path} now with what you have; you can keep researching and "
                "revise it afterwards."
            )
    final = left <= 3 or (seconds_left is not None and seconds_left <= 120)
    parts.append(
        "Write or finish the deliverable in THIS step." if final else "Finish and verify the deliverable now."
    )
    notice = " ".join(parts)
    return f"FINAL STEPS: {notice}" if final else notice


#: Once this much of either budget is spent, only writing the missing
#: deliverable is allowed: every other tool call is refused.
DELIVERABLE_HARD_FRACTION = 0.85

#: Actions that can create a new file at a given path. A patch request edits
#: an existing file, which is not enough to bring a missing deliverable into
#: existence; the multi-file edit can, because one of its per-file writes may
#: target the deliverable.
DELIVERABLE_WRITE_ACTIONS = frozenset(
    {
        "workspacefilewriterequest",
        "multifileeditrequest",
    }
)

#: Model-supplied aliases (from the Tier 1 maps and the fuzzy tiers) that end
#: up dispatched as one of the DELIVERABLE_WRITE_ACTIONS.
_WRITE_ACTION_ALIASES = {
    "write": "workspacefilewriterequest",
    "writefile": "workspacefilewriterequest",
    "filewriterequest": "workspacefilewriterequest",
    "workspacefilewrite": "workspacefilewriterequest",
    "workspacefilewriterequests": "workspacefilewriterequest",
    "multifileedit": "multifileeditrequest",
    "multiedit": "multifileeditrequest",
}

_PSEUDO_DELIVERABLE_PATHS = frozenset({"a cited report"})


def _gate_write_actions(action_name: object) -> str:
    """Normalize a raw action string the dispatch layer will resolve later."""
    normalized = re.sub(r"[\s_]+", "", str(action_name or "")).lower()
    return _WRITE_ACTION_ALIASES.get(normalized, normalized)


def _deliverable_deadline_due(
    iteration: int,
    max_iterations: int,
    seconds_left: float | None,
    seconds_total: float | None,
) -> bool:
    """True once 85% of the step or time budget has been used."""

    used_steps = iteration / max(1, max_iterations)
    if used_steps >= DELIVERABLE_HARD_FRACTION:
        return True
    if seconds_left is None or seconds_total is None or seconds_total <= 0:
        return False
    used_time = (float(seconds_total) - float(seconds_left)) / float(seconds_total)
    return used_time >= DELIVERABLE_HARD_FRACTION


def _norm_deliverable_path(path: str) -> str:
    """Lower-cased workspace path without a leading ``./`` or slashes."""
    cleaned = str(path).strip().strip('"').strip("'").replace("\\", "/")
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return cleaned.lstrip("/").strip().lower()


def _tool_write_paths(action_name: str, payload: object) -> list[str]:
    """Every workspace path the given action would (re)write, best effort."""
    if action_name not in DELIVERABLE_WRITE_ACTIONS or not isinstance(payload, dict):
        return []
    paths: list[str] = []
    direct = payload.get("file_path") or payload.get("path")
    if isinstance(direct, str) and direct.strip():
        paths.append(direct)
    edits = payload.get("edits")
    if isinstance(edits, list):
        for edit in edits:
            if isinstance(edit, dict):
                per_file = edit.get("file_path") or edit.get("path")
                if isinstance(per_file, str) and per_file.strip():
                    paths.append(per_file)
    return paths


def _path_matches_deliverable(candidate: object, deliverable: object) -> bool:
    """A write satisfies a deliverable by equal path or equal basename."""
    cand = _norm_deliverable_path(candidate or "")
    deliv = _norm_deliverable_path(deliverable or "")
    if not cand or not deliv:
        return False
    if cand == deliv:
        return True
    cand_base = cand.rsplit("/", 1)[-1]
    deliv_base = deliv.rsplit("/", 1)[-1]
    return cand_base == deliv_base


def deliverable_deadline_gate(
    *,
    deadline_due: bool,
    missing_deliverables: Iterable[str] = (),
    action_name: object = None,
    payload: object = None,
) -> str | None:
    """Pure hard-deadline gate for a candidate tool call.

    Once ``deadline_due`` is set (85% of the step or time budget used) and a
    required deliverable is still missing, every tool call except a write that
    creates that deliverable is refused: the refusal names the path and says
    only the write is allowed now, because re-reading files that were already
    read serves nothing at that point.

    Returns ``None`` when the call may proceed (deadline not due, nothing
    missing, or the call is a write of the deliverable), else the refusal text.
    """
    missing = [
        str(path).strip()
        for path in missing_deliverables
        if str(path).strip() and str(path).strip() not in _PSEUDO_DELIVERABLE_PATHS
    ]
    if not deadline_due or not missing:
        return None
    target = missing[0]
    write_paths = _tool_write_paths(_gate_write_actions(action_name), payload)
    if any(_path_matches_deliverable(path, target) for path in write_paths):
        return None
    return (
        f"REFUSED at the hard deadline: the required deliverable {target} does not "
        f"exist yet. Only a write that creates {target} (WorkspaceFileWriteRequest) "
        f"is executed now; re-reading files you already read is not needed. Nothing "
        f"else is allowed until the deliverable is written."
    )


#: Actions granted after the write-now point only when they fill a pending
#: section of the deliverable (the escalation that replaces step-count notices
#: with progress-based driving).
DELIVERABLE_FILL_ACTIONS = DELIVERABLE_WRITE_ACTIONS | frozenset(
    {"workspacefilepatchrequest"}
)

#: Research actions the escalation refuses between the write-now point and the
#: first section fill (and, at the hard deadline, refuses everything else too).
_RESEARCH_BLOCK_ACTIONS = frozenset(
    {
        "websearchrequest",
        "webreadrequest",
        "webscraperequest",
        "webscraperrequest",
        "workspacefilereadrequest",
        "workspacesearchrequest",
        "workspacelistrequest",
        "workspacebrowserequest",
        "workspaceshellrequest",
    }
)


def _fill_write_paths(action_name: str, payload: object) -> list[str]:
    """Paths a section-fill write/patch would touch."""
    paths = _tool_write_paths(action_name, payload)
    if action_name == "workspacefilepatchrequest" and isinstance(payload, dict):
        direct = payload.get("file_path") or payload.get("path")
        if isinstance(direct, str) and direct.strip():
            paths.append(direct)
    return paths


def _is_verification_or_delivery_shell(payload: object) -> bool:
    """True for shell commands that verify or deliver work, not read-only research."""
    if not isinstance(payload, dict):
        return False
    command = payload.get("command")
    if isinstance(command, (list, tuple)):
        command = " ".join(str(part) for part in command if str(part).strip())
    if not isinstance(command, str):
        return False
    cmd = " ".join(command.strip().split())
    if not cmd:
        return False

    segments = [seg.strip() for seg in re.split(r"&&|\|\||;|\n|\|", cmd) if seg.strip()]
    if not segments:
        return False

    read_only_patterns = (
        r"^(?:cat|sed|head|tail|grep|rg|find|ls|wc|awk)\b",
        r"^git\s+(?:-C\s+\S+\s+)?(?:log|show|blame)\b",
    )
    is_pure_read_only = all(
        any(re.search(pattern, seg, re.IGNORECASE) for pattern in read_only_patterns)
        for seg in segments
    )
    if is_pure_read_only:
        return False

    verify_patterns = (
        r"\bpytest\b",
        r"\bpython(?:3)?\s+-m\s+pytest\b",
        r"\bruff\b",
        r"\bflake8\b",
        r"\bmypy\b",
        r"\bvitest\b",
        r"\bjest\b",
        r"\bnpm\s+test\b",
        r"\bnpm\s+run\b",
        r"\bcargo\s+test\b",
        r"\bgo\s+test\b",
        r"\bgit\s+(?:-C\s+\S+\s+)?(?:add|commit|status|diff|checkout\s+-b|switch\s+-c)\b",
        r"\bpandoc\b",
        r"\bpython(?:3)?\s+(?:-\w+\s+)*-m\b",
        r"\bpython(?:3)?\s+\S+\.py\b",
    )
    return any(re.search(pattern, cmd, re.IGNORECASE) for pattern in verify_patterns)


_OWN_EVIDENCE_READ_ACTIONS = frozenset(
    {
        "workspacefilereadrequest",
        "workspacebrowserequest",
        "workspacesearchrequest",
        "workspacelistrequest",
    }
)


def _is_sources_path(candidate: object) -> bool:
    """True for a mission-workspace path under ``.sources/``."""
    normalized = _norm_deliverable_path(str(candidate or ""))
    return normalized == ".sources" or normalized.startswith(".sources/")


def _is_own_workspace_evidence_read(
    action_name: str, payload: object, deliverable_paths: Iterable[str]
) -> bool:
    """A read of the mission's own evidence: saved sources or a deliverable.

    These reads are how the model writes a pending section from what it has
    already gathered, so the sections gate never refuses them.
    """
    if action_name not in _OWN_EVIDENCE_READ_ACTIONS or not isinstance(payload, dict):
        return False
    allowed_deliverables = list(deliverable_paths)
    for key in ("file_path", "path", "relative_path"):
        value = payload.get(key)
        if not isinstance(value, str) or not value.strip():
            continue
        if _is_sources_path(value):
            return True
        if any(
            _path_matches_deliverable(value, deliverable)
            for deliverable in allowed_deliverables
        ):
            return True
    return False


def deliverable_writing_gate(
    *,
    escalate: bool,
    deadline_due: bool,
    pending_sections: Iterable[str],
    deliverable_path: object,
    action_name: object = None,
    payload: object = None,
    research_refusal_due: bool = True,
    deliverable_paths: Iterable[str] = (),
) -> str | None:
    """Pure escalation gate driven by deliverable progress, not step counts.

    After the write-now point (75% of a budget) with pending sections and no
    section written yet, every second research action is refused until a
    section fill happens.  At the hard deadline (85%) with the deliverable
    written but still holding pending sections, everything except a write/patch
    targeting a pending deliverable is refused - the same shape as
    :func:`deliverable_deadline_gate`, but reporting pending section names
    instead of a missing file.  Refusals always name the pending sections;
    ``None`` lets the call proceed.

    ``deliverable_paths`` supplies every required deliverable, so a write to any
    of them counts as progress.  Reads of the mission's own evidence - saved
    ``.sources/`` files and the deliverables themselves - are always allowed:
    they are how a pending section gets written.
    """
    pending = [str(name).strip() for name in pending_sections if str(name).strip()]
    if not escalate or not pending or not deliverable_path:
        return None
    targets = [str(path).strip() for path in deliverable_paths if str(path).strip()]
    if str(deliverable_path).strip() not in targets:
        targets.insert(0, str(deliverable_path).strip())
    normalized = _gate_write_actions(action_name)
    if _is_own_workspace_evidence_read(normalized, payload, targets):
        return None
    if normalized in DELIVERABLE_FILL_ACTIONS:
        if any(
            _path_matches_deliverable(path, target)
            for target in targets
            for path in _fill_write_paths(normalized, payload)
        ):
            return None
        if deadline_due:
            return (
                f"REFUSED at the hard deadline: only a write or patch that targets "
                f"{deliverable_path} is executed until every pending section is "
                f"answered. Pending sections: {', '.join(pending)}."
            )
        return None
    if not deadline_due:
        if normalized == "workspaceshellrequest" and _is_verification_or_delivery_shell(payload):
            return None
        if normalized in _RESEARCH_BLOCK_ACTIONS and research_refusal_due:
            return (
                f"REFUSED: {deliverable_path} still has pending sections; fill them "
                f"one at a time before more research. Pending sections: "
                f"{', '.join(pending)}."
            )
        return None
    return (
        f"REFUSED at the hard deadline: {deliverable_path} still has pending "
        f"sections: {', '.join(pending)}. Only a write or patch targeting that "
        f"deliverable is executed now; fill the pending sections with what you "
        f"already know and mark any remaining gaps honestly inside them."
    )


def salvage_write_instruction(
    deliverable: str,
    *,
    citations_required: bool,
) -> str:
    """The instruction that asks the model to write a missing deliverable.

    Only missions whose reports must carry verified citations are asked for a
    source per claim, because a citation demand on a plan, letter, sermon or
    code mission would invite invented references. Everything else is asked to
    use only the facts already gathered. One shared helper keeps the wording
    identical for every mission type.
    """
    instruction = (
        f"Write {deliverable} now as a single WorkspaceFileWriteRequest using "
        "only facts from the findings below"
    )
    if citations_required:
        return instruction + "; cite a source (file:line or URL) for each claim."
    return instruction + "."


def salvage_write_from_reply(reply: str | None, deliverable: str) -> str | None:
    """Accept ONLY a single-file write to the deliverable path.

    The end-of-run salvage inference may answer with anything; only a
    WorkspaceFileWriteRequest (or an accepted alias) whose target matches
    ``deliverable`` is usable. Returns the file content to persist, else
    ``None`` (the attempt is logged and never retried).
    """
    call = extract_action_json(str(reply or ""))
    if not call:
        return None
    action = _gate_write_actions(_normalized_action(call))
    if action != "workspacefilewriterequest":
        return None
    payload = _call_payload(call)
    if not isinstance(payload, dict):
        return None
    if not any(
        _path_matches_deliverable(path, deliverable)
        for path in _tool_write_paths(action, payload)
    ):
        return None
    return str(payload.get("content") or "")


def build_adaptive_guidance(
    *,
    workspace_id: object,
    files_written: int,
    last_status: str | None,
    elapsed_frac: float,
    repeating: bool,
    web_research_calls: int = 0,
    research_closed: bool = False,
    deliverable_kind: str = "code",
    step_notice: str | None = None,
    deliverable_progress_notice: str | None = None,
) -> str:
    """Build the per-iteration guidance the PIPELINE injects to steer the LLM.

    This is state-aware (not a single static instruction): the pipeline knows
    what phase the mission is in and nudges the model toward the efficient next
    move. Pure function so it is unit-testable with plain inputs.

    Args:
        workspace_id: current adopted workspace id (blank/None => not created yet).
        files_written: how many files have been written so far.
        last_status: status of the previous tool result ("ERROR"/"LINT_ERRORS"/...).
        elapsed_frac: fraction of the time budget consumed (0.0-1.0+).
        repeating: True when the pipeline detected a no-progress repeat.
        web_research_calls: how many web-research calls have been made this mission.
        research_closed: True when repeated dead-URL research closed the web phase.
        deliverable_kind: "report" for a document/citation mission (write, don't
            push); "code" keeps the commit-and-push advice for code missions.
        step_notice: step-budget countdown, appended LAST so it is always shown.
        deliverable_progress_notice: "N of M sections answered" progress line,
            prepended FIRST so progress, not step counts, drives the deliverable.
    """
    def _with_progress(text: str) -> str:
        if deliverable_progress_notice and text:
            return f"{deliverable_progress_notice}\n\n{text}"
        return deliverable_progress_notice or text
    # 0) Research is closed: the only useful move left is writing from what was
    # fetched. Web calls are refused at dispatch, so do not suggest more research.
    if research_closed:
        notice = f"\n\n{step_notice}" if step_notice else ""
        return _with_progress(
            "RESEARCH PHASE CLOSED: web search is disabled for this mission "
            "because the last research turns only repeated dead or already-fetched "
            "URLs. Write the final report NOW with WorkspaceFileWriteRequest from "
            "the sources you already fetched, cite only those fetched sources, "
            "verify the file, and call MissionCompleteRequest. Do not call "
            "WebReadRequest or WebSearchRequest again EXCEPT a URL named in a "
            "citation-fix message or a 'did you mean' suggestion; those are the "
            "only way to repair an uncited claim. At most 5 other new URLs remain."
            + notice
        )

    parts: list[str] = []

    # 1) A step just FAILED: highest priority: diagnose, don't blindly retry.
    if str(last_status or "").strip().upper() in _FAILURE_STATUSES:
        parts.append(
            "The previous step FAILED (see LAST TOOL RESULT). Read the actual "
            "error, fix the ROOT CAUSE, and do NOT re-run the same command "
            "unchanged. If you have tried the same fix twice, call "
            "RavenRecallRequest(only='failed') to review what you already tried."
        )

    # 2) Detected no-progress loop: escalate to a different route.
    if repeating:
        parts.append(
            "You appear to be REPEATING a step with no new progress. Change "
            "approach: inspect the source, or call RavenRecallRequest to recall "
            "what worked before. Another identical attempt will fail the same way."
        )

    # 3) Budget awareness: past 70% of the time budget, converge and ship.
    # Research/writing missions must finish the document, not push to GitHub.
    if elapsed_frac >= 0.7:
        if deliverable_kind == "report":
            parts.append(
                "You are past 70% of your time budget. Stop gathering: write the "
                "missing parts of the deliverable from the sources you already "
                "have, verify it, then finish."
            )
        else:
            parts.append(
                "You are past 70% of your time budget. STOP polishing: commit and "
                "PUSH what already works to GitHub now, then emit your LEARNED "
                "lesson. A working pushed repo beats an unfinished perfect one."
            )

    # 4) Web-research convergence nudge: if the model keeps searching but writes
    # nothing, tell it to stop researching and start delivering.
    if not parts and web_research_calls >= 6 and files_written == 0:
        parts.append(
            f"You have already gathered {web_research_calls} web research results "
            "without writing your deliverable yet. Stop browsing and synthesize your "
            "findings into the requested report/output file now with "
            "WorkspaceFileWriteRequest, verify it, and call MissionCompleteRequest."
        )

    # 5) Phase-based batching push (only when not failing/looping/out-of-time).
    if not parts:
        if not (workspace_id and str(workspace_id).strip()):
            parts.append(
                "Start the mission: emit a JSON ARRAY that begins with "
                "WorkspaceCreateRequest and chains the known setup steps "
                "(create workspace -> gh repo create -> WorkspaceSettingsUpdateRequest), "
                "so the whole setup runs from ONE turn."
            )
        else:
            parts.append(
                "Plan several INDEPENDENT steps ahead and emit them as ONE ordered "
                "JSON ARRAY of tool-call objects so they run in a single cycle "
                "(this is how you stay inside the time budget):\n"
                f"{_BATCH_EXAMPLE}\n"
                "Batch what does not depend on another step's OUTPUT (e.g. write "
                "all the source + test files at once). Only emit a SINGLE tool "
                "call when the next action needs a result you must read first "
                "(e.g. run tests, THEN fix the reported failure)."
            )
            if files_written == 0:
                parts.append(
                    "You have written NO files yet; batch your initial project "
                    "files (source, tests, README, pyproject/config) in one array."
                )

    if step_notice:
        parts.append(step_notice)
    return _with_progress("\n\n".join(parts))


def guidance_branch(
    *,
    workspace_id: object,
    last_status: str | None,
    elapsed_frac: float,
    repeating: bool,
    research_closed: bool = False,
) -> str:
    """Return a short tag naming which guidance branch is active this turn.

    Mirrors the priority order in build_adaptive_guidance() so logs can honestly
    report what the pipeline told the model, making batching/convergence effects
    measurable instead of inferred. Pure + unit-testable.
    """
    if research_closed:
        return "research_closed"
    if str(last_status or "").strip().upper() in _FAILURE_STATUSES:
        return "fail"
    if repeating:
        return "repeat"
    if elapsed_frac >= 0.7:
        return "budget"
    if not (workspace_id and str(workspace_id).strip()):
        return "create_ws"
    return "batch"


# Heuristics that identify a *system-maintenance* mission, i.e. one that edits or
# fixes SharedLLM's own source/logs (e.g. "Raven fix the errors appearing in the
# logs"). These run in the Default Workspace. Anything that builds or creates a
# new project must return False so Raven acquires a dedicated workspace instead of
# polluting the Default Workspace.
_MAINTENANCE_PATTERNS = [
    re.compile(r"\bfix (the )?(error|log|bug|issue)s?\b", re.I),
    re.compile(r"\berrors? (in|appearing|from|within)\b", re.I),
    re.compile(r"\bdebug\b.*\b(gateway|server|platform|sharedllm|this repo|the codebase)\b", re.I),
    re.compile(r"\b(repair|patch|fix)\b.*\b(sharedllm|gateway|the server|the platform|this repo)\b", re.I),
    re.compile(r"\bsharedllm\b.*\b(fix|error|bug|log|repair|patch)\b", re.I),
]


def is_system_maintenance_task(query: str | None) -> bool:
    """Return True when the mission is system maintenance on SharedLLM itself.

    Such missions should run in the user's Default Workspace (so Raven edits
    SharedLLM's own code there). Anything that builds/creates a new project must
    return False so Raven is forced to acquire a dedicated workspace.
    """
    if not query:
        return False
    q = query.lower()
    # Strong "build something new" signals => definitely NOT maintenance.
    if any(k in q for k in ("build", "create a", "new ", "space shooter", "scaffold", "make a game", "make an app", "website")):
        return False
    return any(p.search(query) for p in _MAINTENANCE_PATTERNS)


def sanitize_for_llm(obj: Any, depth: int = 0) -> Any:
    """Recursively sanitize any object to remove credentials before feeding to LLM.

    Centralized via :mod:`services.common.sanitizer` (ADR 004). This is a
    credential scrubber only: it does NOT touch ``full_content`` or ``truncated``;
    those are preserved for source persistence and stripped separately by
    :func:`strip_full_content` where tool results become model context.
    """
    if depth > 10:
        return "[REDACTED]"
    if isinstance(obj, str):
        return sanitize_text(obj)
    if isinstance(obj, dict):
        sanitized = {}
        for k, v in obj.items():
            if sanitize_key(str(k), None) == "[REDACTED]":
                sanitized[k] = "[REDACTED]"
            else:
                sanitized[k] = sanitize_for_llm(v, depth + 1)
        return sanitized
    if isinstance(obj, list):
        return [sanitize_for_llm(item, depth + 1) for item in obj]
    return obj


def strip_full_content(obj: Any) -> Any:
    """Recursively remove ``full_content`` keys from an object.

    Keeps ``truncated`` so the model still sees whether a read was capped.
    Used only where tool results become model context (the prompt built for the
    LLM) and in output_log / telemetry, so the uncapped bytes never leak into
    the model's view.  The persisted source files are unaffected because
    :func:`record_fetched_sources` reads ``full_content`` before this is called.
    """
    if isinstance(obj, dict):
        result = {}
        for k, v in obj.items():
            if k == "full_content":
                continue
            if k == _BATCH_RESULTS_KEY and isinstance(v, list):
                result[k] = [strip_full_content(item) for item in v]
            else:
                result[k] = strip_full_content(v)
        return result
    if isinstance(obj, list):
        return [strip_full_content(item) for item in obj]
    return obj


def _event_log_result(exec_data: Any, persisted: list[dict] | None) -> Any:
    """A tool result for the mission event file: scrubbed, with full source text swapped for a pointer."""
    sources = [rec.get("source") for rec in (persisted or []) if rec.get("source")]

    def _swap(obj: Any) -> Any:
        if isinstance(obj, dict):
            out = {}
            for k, v in obj.items():
                if k == "full_content":
                    out[k] = {"saved_to": ".sources/", "sources": sources} if sources else {"saved_to": "not saved"}
                else:
                    out[k] = _swap(v)
            return out
        if isinstance(obj, list):
            return [_swap(item) for item in obj]
        return obj

    return _swap(sanitize_for_llm(exec_data))


#: Document extensions whose presence can satisfy a mission's written deliverable.
GATED_DOC_EXTS = frozenset({"md", "txt", "rst"})
_GATED_DOC_EXT_PATTERN = "|".join(sorted(GATED_DOC_EXTS))
_REQUIRED_DELIVERABLE_RE = re.compile(
    rf"(?<![\w/])((?:\./)?(?:[\w.-]+/)*[\w.-]+\.(?:{_GATED_DOC_EXT_PATTERN}))\b",
    re.IGNORECASE,
)
_WRITE_INTENT_WORDS = frozenset({
    "write", "writes", "written", "save", "saves", "saved", "create", "creates",
    "produce", "produces", "output", "outputs", "generate", "generates", "put",
    "store", "stores", "export", "exports",
})
_LEAD_IN_STRUCTURE_WORDS = frozenset({
    "deliverable", "deliverables", "artifact", "artifacts",
})
_NEGATING_WORDS = frozenset({"not", "never", "dont", "don't", "without", "avoid", "skip"})
_REFERENCE_WORDS = frozenset({"of", "from", "about", "regarding", "using", "with", "per", "via", "on"})
_SENTENCE_BREAK_RE = re.compile(r"[.!?;]\s+|\n+")
_WORD_RE = re.compile(r"[A-Za-z0-9_'-]+")
_DELIVERY_PREPOSITION_RE = re.compile(r"\b(?:as|to|into)\s*$", re.IGNORECASE)
_LIST_ITEM_RE = re.compile(r"^\s*(?:\d+[.)]|[-*+])\s+(.+)$")
_DELIVERABLE_LABEL_LINE_RE = re.compile(
    rf"^(?:\./)?(?:[\w.-]+/)*[\w.-]+\.(?:{_GATED_DOC_EXT_PATTERN})\s*:\s*.+$",
    re.IGNORECASE,
)
_SOURCE_MENTION_RE = re.compile(
    r"\b(?:read|reads|reading|see|sees|consult|consulting|from|based\s+on|"
    r"quote|quoting|cite|citing|use|using|sources?)\s+[`\"']?$",
    re.IGNORECASE,
)


def _has_write_intent(words: list[str], *, window: int | None = None) -> bool:
    """Whether any non-negated write verb appears in (part of) the token list."""
    start = max(0, len(words) - window) if window else 0
    for index in range(len(words) - 1, start - 1, -1):
        if words[index] in _WRITE_INTENT_WORDS and not any(
            word in _NEGATING_WORDS for word in words[max(0, index - 2):index]
        ):
            return True
    return False


def _asks_to_write(prefix: str) -> bool:
    """Whether the text before a document name asks for that document to be made."""
    words = [word.lower() for word in _WORD_RE.findall(prefix)]
    if words and words[-1] in _REFERENCE_WORDS:
        return False  # "write a summary of README.md" mentions a source, not a target.
    if _has_write_intent(words, window=8):
        return True
    # A longer instruction can still name its target with "as/to/into <name>".
    return bool(_DELIVERY_PREPOSITION_RE.search(prefix)) and _has_write_intent(words[:-1])


def _line_is_write_lead_in(line: str) -> bool:
    """Whether a line introduces a list whose items are documents to create.

    A heading or lead-in such as ``Deliverables:``, ``Outputs:`` or
    ``Files to create inside ...:`` makes every document named in the items
    below it a required deliverable, even when the item itself omits a verb.
    """
    words = [word.lower() for word in _WORD_RE.findall(line)]
    if not words:
        return False
    structural = any(word in _LEAD_IN_STRUCTURE_WORDS for word in words)
    if not (structural or _has_write_intent(words)):
        return False
    stripped = line.strip()
    if stripped.endswith(":") or stripped.startswith("#"):
        return True
    if re.search(r"\b(?:following|below)\b", stripped, re.IGNORECASE):
        return True
    # A short standalone lead-in ("Deliverables", "Outputs") is enough.
    return structural and len(words) <= 12


def _deliverable_item_body(line: str) -> str | None:
    """The text of a numbered/bulleted item or a ``Name.ext: description`` line."""
    match = _LIST_ITEM_RE.match(line)
    if match:
        return match.group(1).strip()
    if _DELIVERABLE_LABEL_LINE_RE.match(line.strip()):
        return line.strip()
    return None


def _deliverable_name_counts(prefix: str, *, allow_lead: bool = False) -> bool:
    """Whether a name at the end of ``prefix`` is a document to write.

    ``allow_lead`` carries write intent from the list's heading/lead-in. Even
    then, a name introduced only as reading material ("read notes.md", "based
    on notes.md") is not a deliverable.
    """
    words = [word.lower() for word in _WORD_RE.findall(prefix)]
    if words and words[-1] in _REFERENCE_WORDS:
        return False
    if _has_write_intent(words, window=8):
        return True
    if _DELIVERY_PREPOSITION_RE.search(prefix) and _has_write_intent(words[:-1]):
        return True
    if not allow_lead:
        return False
    if _SOURCE_MENTION_RE.search(prefix):
        return False
    return not any(word in _NEGATING_WORDS for word in words[-3:])


def required_deliverables(query: str) -> list[str]:
    """Document paths a mission explicitly asks to write, not merely mention.

    Detects path-like tokens with one of the gated document extensions (the same
    set the citation gate reads). A name counts when a write-intent verb appears
    in the eight words before it, when an "as/to/into <name>" phrase follows
    such a verb, or when it is an item (numbered, bulleted, or ``Name.ext:``)
    under a heading/lead-in with write intent ("Deliverables", "Outputs",
    "Files to create", "... to create inside ..."). A name introduced only as
    material to read ("read notes.md", "based on notes.md") never counts.
    Normalizes quotes/backticks/trailing punctuation, preserves order without
    duplicates, and keeps no mission-specific filenames.
    """
    found: list[str] = []
    lead_intent = False
    for raw_line in str(query or "").splitlines() or [""]:
        if not raw_line.strip():
            continue
        item_body = _deliverable_item_body(raw_line)
        if item_body is not None:
            allow_lead = lead_intent
        else:
            lead_intent = _line_is_write_lead_in(raw_line.strip())
            item_body = raw_line.strip()
            allow_lead = False
        for sentence in _SENTENCE_BREAK_RE.split(item_body):
            for match in _REQUIRED_DELIVERABLE_RE.finditer(sentence):
                if not _deliverable_name_counts(
                    sentence[:match.start()], allow_lead=allow_lead
                ):
                    continue
                path = match.group(1).strip("\"'`").rstrip(".,;:!?)]}>")
                if path.startswith("./"):
                    path = path[2:]
                extension = path.rsplit(".", 1)[-1].lower()
                path = f"{path[: -(len(extension) + 1)]}.{extension}" if extension else path
                if path not in found:
                    found.append(path)
    return found


async def missing_required_deliverables(
    query: str,
    read_workspace_text: Callable[[str], Awaitable[str | None]],
    *,
    citations_required: bool = False,
    gated_reports: Iterable[str] = (),
    written_files: Iterable[str] = (),
) -> list[str]:
    """All documents the mission must write that are absent from its workspace.

    ``read_workspace_text`` returns ``None`` for a missing/unreadable file and a
    string (possibly empty) for an existing one. A path also counts as present
    when one of ``written_files`` shares its basename (case-insensitively), so a
    copy written in a subfolder satisfies the requirement. When a mission demands
    citations but names no document, at least one gated report must be written.
    """
    written_basenames = {
        os.path.basename(str(path)).lower() for path in written_files if path
    }
    paths = required_deliverables(query)
    missing: list[str] = []
    for path in paths:
        if os.path.basename(path).lower() in written_basenames:
            continue
        if await read_workspace_text(path) is None:
            missing.append(path)
    if not paths and citations_required and not any(gated_reports):
        missing.append("a cited report")
    return missing


async def missing_required_deliverable(
    query: str,
    read_workspace_text: Callable[[str], Awaitable[str | None]],
    *,
    citations_required: bool = False,
    gated_reports: Iterable[str] = (),
    written_files: Iterable[str] = (),
) -> str | None:
    """First document the mission must write that is absent from its workspace."""
    missing = await missing_required_deliverables(
        query,
        read_workspace_text,
        citations_required=citations_required,
        gated_reports=gated_reports,
        written_files=written_files,
    )
    return missing[0] if missing else None


def _payload_for_action_log(payload: object) -> object:
    """Deep-copied payload with credential keys redacted (ADR 004 central sanitizer)."""
    if payload is None:
        return None
    try:
        log_payload = json.loads(json.dumps(payload))
    except Exception:
        log_payload = payload
    from services.common.sanitizer import sanitize_dict
    return sanitize_dict(log_payload)


def _tool_result_message(result: Any) -> str:
    if isinstance(result, dict):
        message = result.get("message")
        if message:
            return str(message)
        return "Error" if is_tool_failure(result) else "Success"
    return "Success" if result is None else str(result)


async def announce_read_only_batch(
    calls: list[dict],
    stream_event: Callable[[str, str], Awaitable[Any]],
) -> None:
    """Emit the same action/action_payload events as a sequential tool call."""
    for call in calls:
        name = _normalized_action(call)
        await stream_event("action", f"Executing Tool: {name}")
        await stream_event("action_payload", json.dumps(_payload_for_action_log(_call_payload(call)), indent=2))


async def record_read_only_batch_members(
    calls: list[dict],
    results: list[Any],
    events: Any,
    stream_event: Callable[[str, str], Awaitable[Any]],
    *,
    persisted_by_member: list[list[dict]] | None = None,
    batch_persisted: list[dict] | None = None,
) -> None:
    """Record one tool_result/result event per member of a parallel read batch."""
    for index, (call, result) in enumerate(zip(calls, results, strict=False)):
        persisted = (
            persisted_by_member[index]
            if persisted_by_member and index < len(persisted_by_member)
            else batch_persisted
        )
        name = _normalized_action(call)
        payload = _call_payload(call)
        events.record_raw("tool_result", {
            "tool": name,
            "request": sanitize_for_llm(payload),
            "result": _event_log_result(result, persisted),
        })
        await stream_event("action", f"Executing Tool: {name}")
        await stream_event("action_payload", json.dumps(_payload_for_action_log(payload), indent=2))
        await stream_event(
            "result_error" if is_tool_failure(result) else "result_success",
            _tool_result_message(result),
        )


async def _record_internal_call(
    action_name: str,
    payload: object,
    exec_data: Any,
    events: Any,
    stream_event: Callable[[str, str], Awaitable[Any]],
    *,
    loop_history: list[tuple[str, bool, str]] | None = None,
    emit_result: bool = True,
) -> None:
    """Put a gateway-handled tool call on the same record as a posted tool.

    Tools handled in-loop set ``_skip_post`` and therefore bypass the HTTP block
    that normally emits the live ``action_payload``, the full ``tool_result``
    event, the result stream event, and the ``detect_mission_loop`` history.
    Emit all of those here so Inspect, ``.raven/events``, the live trace, and the
    loop guard see what the gateway did, with the same redaction as the posted
    path. Callers that already emitted a result event (delegation) can suppress
    it with ``emit_result=False``; only one event is ever emitted per call.
    """
    await stream_event("action_payload", json.dumps(_payload_for_action_log(payload), indent=2))
    events.record_raw("tool_result", {
        "tool": action_name,
        "request": sanitize_for_llm(payload),
        "result": _event_log_result(exec_data, None),
    })
    if loop_history is not None:
        # Same tuple shape, signature and failure digest as the posted path in
        # AgentLoop: an in-loop tool that fails over and over must reach the
        # guard instead of spinning until the iteration cap.
        failed = is_tool_failure(exec_data)
        sig = action_signature(action_name, payload if isinstance(payload, dict) else None)
        loop_history.append((sig, not failed, error_digest(exec_data) if failed else ""))
    if emit_result:
        await stream_event(
            "result_error" if is_tool_failure(exec_data) else "result_success",
            _tool_result_message(exec_data),
        )


# --- HARDENED OLLAMA PROVIDER ---

class MissionKilledError(Exception):
    """Raised when a mission's kill flag is set mid-inference.

    Lets the agent loop short-circuit a long-running LLM stream and
    terminate the mission cleanly instead of hanging until the kill
    flag is (belatedly) checked at the top of the next iteration.
    """


class OllamaProvider(BaseLLMProvider):
    def __init__(self, base_url: str, timeout: float | aiohttp.ClientTimeout = 300.0):
        self.base_url = base_url.rstrip("/")
        # Last Ollama stop reason ("length" when num_predict cut the reply off).
        self.last_done_reason: str | None = None
        # `total` caps the whole request; `sock_read` caps the gap between
        # successive chunks so a stream that stops producing data (e.g. a
        # wedged upstream) raises instead of blocking for minutes. `connect`
        # fails fast if the host is briefly unreachable so callers can retry.
        #
        # BUGFIX (observed live): a hard sock_read=60 cap is WRONG for
        # large-context inference. During the prompt-eval / prefill phase the
        # model legitimately emits NO chunks for a long time (prefilling tens of
        # thousands of tokens on num_ctx=32k-64k can take well over a minute
        # before the first token streams). The old `min(to, 60)` fired sock_read
        # mid-prefill, the inner streaming loop retried (range(3)), and each retry
        # RESTARTED the whole request -> re-prefilled -> timed out again. This is
        # exactly why raising num_ctx made missions *slower* and produced the
        # tell-tale 30s-quantised "inference completed in 150006ms / 240011ms"
        # stalls: they were stacked prefill timeouts + retries, not real
        # generation. `total` already bounds the whole request, so sock_read only
        # needs to catch a *truly* wedged stream, so make it a large fraction of
        # total (min 180s) instead of a tiny fixed cap.
        if isinstance(timeout, aiohttp.ClientTimeout):
            self.timeout = timeout
        else:
            to = float(timeout) if timeout else 300.0
            read_to = max(180.0, to * 0.8)
            # The connect limit comes from LOCAL_AI_CONNECT_TIMEOUT_S: a powered-off
            # box is noticed in seconds and opens the local AI's breaker (local_ai.py).
            connect_to = local_ai.SETTINGS.connect_timeout
            self.timeout = aiohttp.ClientTimeout(
                total=to, connect=connect_to * 2, sock_connect=connect_to, sock_read=read_to
            )
        local_ai.LLM.set_url(self.base_url)

    async def _wait_for_model(
        self, client: aiohttp.ClientSession, model: str, timeout: float = 120.0
    ) -> None:
        """Poll /api/ps until the target model appears in loaded models.

        Prevents 404s when the model is cold-loaded: /api/chat returns 404
        until Ollama has finished loading the weights into VRAM.
        """
        deadline = asyncio.get_running_loop().time() + timeout
        while asyncio.get_running_loop().time() < deadline:
            try:
                resp = await client.get(
                    f"{self.base_url}/api/ps",
                    timeout=aiohttp.ClientTimeout(total=3.0, sock_connect=2.5),
                )
                if resp.status == 200:
                    data = await resp.json()
                    loaded = data.get("models") or data.get("slots") or []
                    for entry in loaded:
                        if isinstance(entry, dict) and entry.get("model", "").endswith(model):
                            log.info(
                                f"[OllamaProvider-Hardened] Model {model} loaded "
                                f"({entry.get('size', 0) / 1e9:.1f} GB)"
                            )
                            return
                        elif isinstance(entry, str) and entry == model:
                            log.info(f"[OllamaProvider-Hardened] Model {model} loaded")
                            return
                # Check slots; if available, model may already be loaded
                slots = data.get("slots") or data.get("active_requests", {})
                if isinstance(slots, dict):
                    for req_model in slots:
                        if isinstance(req_model, str) and req_model.endswith(model):
                            log.info(f"[OllamaProvider-Hardened] Model {model} active in slots")
                            return
                    if isinstance(data.get("slots"), dict) and data["slots"].get("available", 0) > 0:
                        log.info(
                            "[OllamaProvider-Hardened] No active slots, but slot pool available; model may be preloaded"
                        )
                        return
            except Exception as e:
                if is_unreachable(e):
                    raise  # the machine is off: waiting two minutes for it to load a model is pointless
            await asyncio.sleep(2)
        log.warning(
            f"[OllamaProvider-Hardened] Timed out waiting for model {model} "
            f"after {timeout}s; attempting request anyway"
        )

    async def generate(
        self,
        model: str,
        messages: list[dict[str, str]],
        options: dict[str, Any] | None = None,
        chunk_callback: Callable[[str], Awaitable[None]] | None = None
    ) -> str:
        self.last_done_reason = None
        opts = dict(options or {})
        effort = opts.pop("reasoning_effort", None)
        harness = opts.pop("harness", None)
        budget_path = opts.pop("budget_path", "")
        speech_stream = bool(opts.pop("speech_stream", False))
        opts.pop("capture_thinking", None)  # this provider keeps reasoning internal
        raw_priority = opts.pop("priority", None)
        request_source = str(opts.pop("request_source", None) or "shared-llm/app")
        headers = {"X-Request-Source": request_source}
        if raw_priority is not None:
            with contextlib.suppress(TypeError, ValueError):
                headers["X-Priority"] = str(int(raw_priority))
        show_thinking = opts.get("show_thinking", False)
        harness_thinks = reff.harness_thinks(
            harness,
            speech_stream=speech_stream,
            budget_path=budget_path,
        )

        payload = {
            "model": model,
            "messages": messages,
            "stream": True,  # Hardened: Always stream
            "options": opts
        }
        reff.attach_chat_template_effort(payload, effort)
        if harness_thinks:
            payload["think"] = True
            payload["enable_thinking"] = True
            opts["think"] = True
            opts["enable_thinking"] = True
        elif not show_thinking:
            payload["think"] = False
            payload["enable_thinking"] = False
            opts["think"] = False
            opts["enable_thinking"] = False

        full_content = ""
        async with shared_http_client() as client:
            # Wait for model to be loaded before attempting streaming request.
            # This prevents 404s caused by cold-start (model weights not yet
            # in VRAM): /api/chat returns 404 until loading completes.
            await self._wait_for_model(client, model, timeout=120.0)

            log.info(f"[OllamaProvider-Hardened] Calling {self.base_url}/api/chat for model {model}")
            if not chunk_callback:
                resp = await client.post(f"{self.base_url}/api/chat", json=payload, headers=headers, timeout=self.timeout)
                resp.raise_for_status()
                raw_text = (await resp.text()).strip()
                if not raw_text:
                    return ""

                if "\n" in raw_text:
                    lines = [line.strip() for line in raw_text.split("\n") if line.strip()]
                    content = ""
                    for line in lines:
                        try:
                            data = json.loads(line)
                            if "error" in data:
                                raise RuntimeError(f"Provider error: {data['error']}")
                            msg = data.get("message", {})
                            chunk = msg.get("content") or ""
                            content += chunk
                            if data.get("done_reason"):
                                self.last_done_reason = data.get("done_reason")
                            if data.get("done"):
                                break
                        except json.JSONDecodeError:
                            continue
                    # Only fall back to thinking if content is completely empty
                    if not content.strip():
                        for line in lines:
                            try:
                                data = json.loads(line)
                                msg = data.get("message", {})
                                thinking = msg.get("thinking") or ""
                                content += thinking
                            except json.JSONDecodeError:
                                continue
                    # Strip thinking blocks unless explicitly requested
                    if not show_thinking:
                        content = strip_thinking_blocks(content)
                    return content

                try:
                    data = json.loads(raw_text)
                    if "error" in data:
                        raise RuntimeError(f"Provider error: {data['error']}")
                    self.last_done_reason = data.get("done_reason")
                    msg = data.get("message", {})
                    content = msg.get("content") or ""
                    # Only fall back to thinking if content is completely empty
                    if not content.strip():
                        content = msg.get("thinking") or ""
                    # Strip thinking blocks unless explicitly requested
                    if not show_thinking:
                        content = strip_thinking_blocks(content)
                    return content

                except json.JSONDecodeError as e:
                    log.error(f"[OllamaProvider-Hardened] Failed to parse JSON: {raw_text[:100]}... Error: {e}")
                    return ""

            # Streaming path (used by AgentLoop)
            # Streaming path (used by AgentLoop). Retry transient connection
            # errors (e.g. a brief upstream flap) before handing off to the
            # AgentLoop's own retry, so one blip doesn't burn a whole
            # attempt waiting on the 300s timeout.
            last_err: Exception | None = None
            for _attempt in range(3):
                buf = ""
                think_filter = StreamingThinkingFilter()
                try:
                    async with client.post(
                        f"{self.base_url}/api/chat", json=payload,
                        headers=headers,
                        timeout=self.timeout,
                    ) as response:
                        response.raise_for_status()
                        async for raw_line in response.content:
                            clean_line = raw_line.decode("utf-8", errors="replace").strip()
                            if not clean_line:
                                continue
                            try:
                                chunk_json = json.loads(clean_line)
                                if "error" in chunk_json:
                                    raise RuntimeError(f"Provider error: {chunk_json['error']}")
                                content = chunk_json.get("message", {}).get("content") or ""
                                if content:
                                    buf += content
                                    clean_content = think_filter.process(content) if not show_thinking else content
                                    if clean_content:
                                        await chunk_callback(clean_content)
                                if chunk_json.get("done_reason"):
                                    self.last_done_reason = chunk_json.get("done_reason")
                                if chunk_json.get("done"):
                                    break
                            except RuntimeError:
                                raise
                            except Exception as e:
                                log.error(f"Error parsing streaming chunk: {e} | Raw line: {clean_line!r}")
                        if not show_thinking:
                            tail_clean = think_filter.flush()
                            if tail_clean:
                                await chunk_callback(tail_clean)
                    full_content = buf
                    break  # success
                except RuntimeError:
                    raise  # provider errors are fatal -> AgentLoop retry
                except (TimeoutError, aiohttp.ClientError) as e:
                    if is_unreachable(e):
                        raise  # cannot connect at all: the breaker takes it from here, no retry
                    last_err = e
                    log.warning(
                        f"[OllamaProvider-Hardened] stream attempt "
                        f"{_attempt + 1}/3 failed: {e}; retrying"
                    )
                    await asyncio.sleep(3 * (_attempt + 1))
            else:
                if last_err:
                    raise last_err
        # Strip thinking blocks from final content unless explicitly requested
        if not show_thinking:
            full_content = strip_thinking_blocks(full_content)
        return full_content

log = logging.getLogger("gateway.agent_loop")


def _hub_tool_unavailable(action_name: str) -> dict | None:
    """The tool result for a device tool named while no home hub is set up; None otherwise.

    Such a tool is not offered in the prompt (``hub_tool_prompt``) and is not sent anywhere
    if the model names one anyway, or an alias resolves to one. The model is told why, in the
    words execution uses, so it can say so instead of retrying.
    """
    if not hub_tool_withheld(action_name):
        return None
    from services.common.hub_login import NO_HUB_MESSAGE

    return {"status": "ERROR", "message": NO_HUB_MESSAGE}


ALLOWED_TOOLS = {
    "lightcontrolrequest", "nightlightrequest", "mediaplayrequest", "mediatransportrequest", "mediastatusrequest",
    "tvcastrequest", "videoplayrequest", "climaterequest", "securityrequest",
    "announcementrequest", "haservicerequest", "calendarrequest",
    "noterequest", "mealplanrequest", "chorerequest", "timerrequest", "todolistrequest", "talkrequest",
    "websearchrequest", "webreadrequest", "webscraperrequest", "codesearchrequest", "dockerlogsrequest",
    "gitoperationrequest", "deploymentrequest", "capabilityindexrequest",
    "volumeinventoryrequest", "workspacefilereadrequest",
    "workspacefilewriterequest", "workspacefilepatchrequest",
    "multifileeditrequest",
    "workspacelintrequest", "workspacesearchrequest",
    "workspaceshellrequest", "workspacelistrequest", "workspacebrowserequest",
    "storagefilereadrequest",
    "storagefilewriterequest", "storagelistrequest", "workspacebootstraprequest",
    "workspacecreaterequest", "workspacesettingsupdaterequest",
    "systemlearningrequest", "redisinspectrequest", "discoverysyncrequest", "storageindexrequest",
    "dockercomposerequest", "identityrequest", "identitymanagerequest", "controlplanerequest", "restart_service",
    "audiobookshelfrequest", "biblerequest", "calibrerequest", "llminforequest", "llmruntimestatusquery", "contextsearchrequest", "haconfigrequest",
    "entitysearchrequest", "logbookrequest", "homeeventsqueryrequest", "executionlogrequest",
    "documentbroadcastrequest", "nightmoderequest", "dropinrequest", "ttsrequest", "sttrequest", "storagetexttorequest",
    "audiobookregeneraterequest",
    "aicapabilitiesrequest",
    # Advertised by tool_builder._Tool and dispatched by prose_tools, but absent
    # from this set until now. ALLOWED_TOOLS is the hard gate at the action
    # dispatcher (`if action_name not in ALLOWED_TOOLS:`), so a model naming any
    # of these correctly fell through to the Tier-3 fuzzy matcher, which rewrote
    # the call to a DIFFERENT tool and dispatched it: ImageEditRequest ->
    # climaterequest, ImageGenerationRequest -> gitoperationrequest, OcrRequest ->
    # the bare token "request", RavenMissionRequest -> redisinspectrequest.
    # Editing a photo silently turned the heating on. Same class of bug as the
    # git-verb fast-path below; same fix.
    "imagegenerationrequest", "imageeditrequest", "ocrrequest", "ravenmissionrequest",
    # Alpaca's audio side, reached through the podcast studio on the dashboard.
    # Whitelisted for the same reason as the four above: an absent name is not
    # rejected, it is fuzzy-matched into something else, and these are lexically
    # close enough to the climate and TTS tools to be rewritten into one of them.
    "podcastrenderrequest", "speakeridentifyrequest", "listvoicesrequest",
    # Found by test_podcast_tools.py, which walks every _RAVEN_TOOL_TABLE row
    # rather than just the tool_builder and prose_tools sources. Scanning the
    # network was being rewritten into a workspace file search, and the
    # storage TTS row into a bare text-to-TextRequest call.
    "networkdevicescanrequest", "storagetexttoaudiorequest", "vacuumrequest",
    # Browser automation: an unknown name here is fuzzy-matched into a web
    # search, which would silently turn "click the login button" into a text
    # query instead of driving the page.
    "browserautomationrequest",
    "ghrequest",
    "ravenrecallrequest",
    "workspaceportexposerequest", "workspace_expose_port", "expose_port", "port_expose",
    # Mission discipline: the objectives checklist and the debrief (services/gateway/mission_discipline.py).
    "missionobjectivesrequest", "missioncompleterequest",
    # Quote exact lines from a source this mission already fetched. In-process;
    # an absent name would be fuzzy-matched into an unrelated tool.
    "sourcequoterequest",
    # Cross-harness delegation (services/gateway/harness_bridge.py). An absent
    # name is not refused: it is fuzzy-matched into an unrelated tool, so these
    # must be listed even though they dispatch in-process below.
    "delegateravenrequest", "delegateworkspacerequest", "delegatelookuprequest",
    "delegatesubagentrequest", "delegatenotifyrequest", "delegatecuratorrequest",
    # Aliases and Hallucination-prefixed tools
    "git_status", "git_diff", "git_log", "git_add", "git_commit", "git_push", "git_pull", "git_sync",
    "workspace_file_read", "workspace_file_write", "workspace_file_patch",
    "status", "diff", "add", "commit", "push", "pull", "log",
    # Common LLM hallucination patterns (tool_name, function_name, command)
    "tool_name", "function_name", "command", "operation", "target",
    # Parameter hallucination patterns
    "parameters", "request", "input",
    # Search/query variations
    "search_query", "query_text", "response_format",
    # Additional Git operations
    "git_branch", "git_checkout", "git_reset", "git_stash", "git_blame",
    "git_show", "git_revert", "git_tag", "git_remote",
    # Workspace variations
    "workspace_list", "workspace_delete", "workspace_create",
    # Storage variations
    "storage_delete", "storage_move", "storage_rename", "storage_copy",
    # Browser variations
    "browser_screenshot", "browser_click", "browser_type", "browser_navigate",
    # Media variations
    "media_search", "media_library", "media_queue", "media_playlist",
    # Docker variations
    "docker_ps", "docker_exec", "docker_stop", "docker_start", "docker_restart", "docker_build",
    # Home Assistant variations
    "ha_call_service", "ha_get_state", "ha_set_state", "ha_get_entities",
    # Note variations
    "note_create", "note_delete", "note_list", "note_update",
    "create_note", "delete_note",
    # Calendar variations
    "calendar_create", "calendar_delete", "calendar_list", "calendar_update",
    # Security variations
    "security_lock", "security_unlock", "security_arm", "security_disarm",
    # Climate variations
    "climate_set_temperature", "climate_set_mode", "climate_toggle",
    # Light variations
    "light_on", "light_off", "light_brightness", "light_color",
    # Timer variations
    "timer_start", "timer_stop", "timer_pause", "timer_resume",
    # Talk variations
    "talk_speak", "talk_stop", "talk_silence",
    # Learning variations
    "learn_add", "learn_remove", "learn_forget",
    # Intercom variations
    "intercom_start", "intercom_end", "intercom_list",
    # Telemetry variations
    "telemetry_enroll", "telemetry_unenroll", "telemetry_list", "telemetry_query",
    # Identity variations
    "identity_list", "identity_update", "identity_delete",
    # Deployment variations
    "deploy_restart", "deploy_status", "deploy_logs",
    # Diagnostics variations
    "diagnostics_check", "diagnostics_report", "diagnostics_screenshot"
}

# The Workspace Studio's tools run in this process as the mission's user
# (services/gateway/studio/tools.py); they are workspace tools, so the mission's
# workspace is forced onto them like any other.
STUDIO_TOOL_ACTIONS = frozenset(name.lower() for name in studio_tools.TOOL_ACTIONS)
ALLOWED_TOOLS |= STUDIO_TOOL_ACTIONS
WORKSPACE_TOOL_ACTIONS |= STUDIO_TOOL_ACTIONS

# Delegation runs in-process against services/gateway/harness_bridge.py: there is
# no HTTP endpoint, because the bridge is the only place allowed to fan a call
# out to another harness with the caller's own credentials.
DELEGATION_ACTIONS = frozenset({
    "delegateravenrequest",
    "delegateworkspacerequest",
    "delegatelookuprequest",
    "delegatesubagentrequest",
    "delegatenotifyrequest",
    "delegatecuratorrequest",
})


def _delegation_bool(value: object, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() not in ("", "0", "false", "no", "off")


def _delegation_paths(value: object) -> list[str] | None:
    if value is None or value == "":
        return None
    if isinstance(value, str):
        paths = [p.strip() for p in value.split(",") if p.strip()]
    elif isinstance(value, (list, tuple, set)):
        paths = [str(p).strip() for p in value if str(p).strip()]
    else:
        paths = [str(value).strip()]
    return paths or None


def _delegation_call(action_name: str, payload: dict, fallback_workspace_id: str | None) -> tuple[str, dict]:
    """Map a Delegate*Request payload onto the bridge function and keyword args."""
    norm = re.sub(r"[\s_]+", "", str(action_name or "")).lower()
    if norm not in DELEGATION_ACTIONS:
        raise ValueError(f"Unknown delegation action: {action_name}")

    def text(key: str) -> str:
        value = payload.get(key)
        return str(value or "").strip()

    def workspace() -> str | None:
        return text("workspace_id") or (str(fallback_workspace_id) if fallback_workspace_id else None)

    if norm == "delegateravenrequest":
        goal = text("goal") or text("task") or text("query")
        return "delegate_to_raven", {
            "goal": goal,
            "workspace_id": workspace(),
            "context_summary": text("context_summary"),
            "notify_on_complete": _delegation_bool(payload.get("notify_on_complete"), True),
            "model": text("model") or None,
        }
    if norm == "delegateworkspacerequest":
        return "delegate_to_workspace", {
            "workspace_id": workspace(),
            "prompt": text("prompt") or text("task") or text("query"),
            "mode": text("mode") or "single_task",
            "async_mode": _delegation_bool(payload.get("async_mode"), False),
        }
    if norm == "delegatelookuprequest":
        return "delegate_lookup", {
            "query": text("query") or text("question"),
            "domain": text("domain"),
        }
    if norm == "delegatesubagentrequest":
        try:
            turns = int(payload.get("max_turns") or 6)
        except (TypeError, ValueError):
            turns = 6
        return "delegate_explorer_subagent", {
            "question": text("question") or text("task") or text("query"),
            "workspace_id": workspace(),
            "paths": _delegation_paths(payload.get("paths")),
            "max_turns": max(1, min(turns, 6)),
        }
    if norm == "delegatecuratorrequest":
        try:
            prio = int(payload.get("priority") or 2)
        except (TypeError, ValueError):
            prio = 2
        try:
            limit = int(payload.get("limit") or 0) or None
        except (TypeError, ValueError):
            limit = None
        try:
            after = int(payload.get("after") or 0)
        except (TypeError, ValueError):
            after = 0
        return "delegate_to_curator", {
            "operation": text("operation") or text("sub_action"),
            "worktree": text("worktree"),
            "brief": text("brief") or text("goal"),
            "title": text("title"),
            "kind": text("kind") or "backend_agentic",
            "priority": prio,
            "job_id": text("job_id"),
            "text": text("text") or text("message"),
            "reason": text("reason"),
            "delivery": text("delivery") or "queue",
            "session_id": text("session_id"),
            "harness": text("harness"),
            "state": text("state"),
            "limit": limit,
            "after": after,
            "is_non_private_confirmed": _delegation_bool(payload.get("is_non_private_confirmed"), False),
            "workspace_id": workspace(),
        }
    return "delegate_notify", {
        "message": text("message"),
        "title": text("title") or "Jarvis",
        "target_user": text("target_user") or None,
        "link": payload.get("link"),
        "mission_id": payload.get("mission_id"),
        "workspace_id": workspace(),
    }


async def run_delegation(
    action_name: str,
    payload: dict | None,
    creds: ResolvedCredentials,
    *,
    workspace_id: str | None = None,
    event_callback: Callable[[dict], Awaitable[None]] | None = None,
) -> dict:
    """Dispatch one Delegate*Request action through the harness bridge.

    Returned as a dict so the AgentLoop's normal ``exec_data`` handling (message,
    status, sanitisation) keeps working unchanged.
    """
    from services.gateway import harness_bridge

    data = dict(payload) if isinstance(payload, dict) else {}
    data.pop("user_context", None)
    try:
        func_name, kwargs = _delegation_call(action_name, data, workspace_id)
    except ValueError as exc:
        return {"status": "ERROR", "message": str(exc)}
    func = getattr(harness_bridge, func_name)
    call_kwargs: dict = {"creds": creds, "source_harness": "raven", **kwargs}
    if func_name == "delegate_explorer_subagent":
        call_kwargs["event_callback"] = event_callback
    raw = await func(**call_kwargs)
    try:
        result = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError):
        result = {"status": "ERROR", "message": str(raw)}
    return result if isinstance(result, dict) else {"status": "ERROR", "message": str(result)}


def _extract_json_with_brace_depth(text: str, start: int = 0) -> dict | list | None:
    """Extract JSON from text using brace-depth tracking for accurate nesting."""
    if not text:
        return None
    depth = 0
    start_brace = -1
    for i in range(start, len(text)):
        ch = text[i]
        if ch == '{' or ch == '[':
            if depth == 0:
                start_brace = i
            depth += 1
        elif ch == '}' or ch == ']':
            depth -= 1
            if depth == 0 and start_brace != -1:
                candidate = text[start_brace:i+1]
                try:
                    return json.loads(candidate)
                except Exception:
                    try:
                        cleaned = re.sub(r",\s*([\]}])", r"\1", candidate)
                        return json.loads(cleaned)
                    except Exception:
                        pass
                break
    return None


def _deep_find(node: object, key: str) -> object:
    """Recursively search a (possibly nested) dict/list for the first ``key``."""
    if isinstance(node, dict):
        if key in node:
            return node[key]
        for v in node.values():
            found = _deep_find(v, key)
            if found is not None:
                return found
    elif isinstance(node, list):
        for item in node:
            found = _deep_find(item, key)
            if found is not None:
                return found
    return None


# File/workspace tool types whose payloads MUST carry a real path + (for writes)
# real content. These are the calls most often emitted as a truncated bag-of-words
# dict when generation is cut mid-file-write; executing such garbage poisons the
# workspace, so every extraction path funnels through this gate.
_STRUCTURED_TOOL_ACTIONS = (
    "WorkspaceFileWriteRequest",
    "WorkspaceFilePatchRequest",
    "WorkspaceFileReadRequest",
)


def _structured_tool_problem(obj: object) -> str | None:
    """Name the exact field that makes a structured call unusable, or None.

    Rejects the live-observed failure mode where a truncated generation emits a
    flat bag-of-words dict like {"file_path":":", "envdiff":"/core.py",
    "content":":"}: file_path is a stub (":"/"."/"/") and content is a 1-char
    stub or a dict of words. A patch call is validated by its ``chunks`` (each
    chunk needs ``old_text``/``new_text``), never by a ``content`` field: the
    live mission's WorkspaceFilePatchRequest was discarded as malformed because
    the old gate demanded ``content`` from patches too.
    """
    if not isinstance(obj, dict):
        return "the tool call is not a JSON object"
    action = obj.get("action") or obj.get("@type")
    if action not in _STRUCTURED_TOOL_ACTIONS:
        return None
    fp = obj.get("file_path") or obj.get("path") or obj.get("relative_path")
    if not isinstance(fp, str) or not fp.strip() or fp.strip() in (":", ".", "/"):
        return (
            f"field 'file_path' is missing or not a real path "
            f"(got {fp!r})"
        )
    if action == "WorkspaceFileReadRequest":
        return None
    if action == "WorkspaceFileWriteRequest":
        content = obj.get("content")
        if content is None:
            return "field 'content' is missing"
        if not isinstance(content, str):
            return f"field 'content' must be a string (got {type(content).__name__})"
        if len(content.strip()) < 5:
            return "field 'content' is too short to be a real file body"
        return None
    # WorkspaceFilePatchRequest
    chunks = obj.get("chunks")
    if chunks is None:
        chunks = obj.get("patch")
    if chunks is None:
        chunks = obj.get("patches")
    if not isinstance(chunks, list) or not chunks:
        return "field 'chunks' is missing or empty (expected a non-empty list)"
    for index, chunk in enumerate(chunks):
        if not isinstance(chunk, dict):
            return f"field 'chunks[{index}]' is not an object"
        old_text = chunk.get("old_text")
        if old_text is None:
            old_text = chunk.get("target_content")
        new_text = chunk.get("new_text")
        if new_text is None:
            new_text = chunk.get("replacement_content")
        if old_text is None:
            return f"field 'chunks[{index}].old_text' is missing"
        if not isinstance(old_text, str):
            return f"field 'chunks[{index}].old_text' must be a string"
        if new_text is None:
            return f"field 'chunks[{index}].new_text' is missing"
        if not isinstance(new_text, str):
            return f"field 'chunks[{index}].new_text' must be a string"
    return None


def _valid_structured_tool(obj: dict) -> bool:
    """True only if a file-write/read/patch call has a usable payload."""
    return _structured_tool_problem(obj) is None


def _normalize_tool(obj: dict) -> dict | None:
    """Ensure a tool-call dict carries an 'action' discriminator, inferring it when absent."""
    if not isinstance(obj, dict):
        return None
    obj = dict(obj)

    # Top-level OpenAI-style tool_calls array
    if isinstance(obj.get("tool_calls"), list) and obj["tool_calls"]:
        first = obj["tool_calls"][0]
        if isinstance(first, dict):
            obj = {**first}

    # Unwrap CapabilityRequest-style wrappers {capability: X, request: {...}}
    if "capability" in obj and isinstance(obj.get("request"), dict):
        inner = dict(obj["request"])
        cap = obj.get("capability")
        if cap:
            inner.setdefault("@type", cap)
            inner.setdefault("action", cap)
        obj = inner

    # OpenAI-style nested function call (fire whenever a 'function' key is present,
    # regardless of the surrounding 'type')
    func = obj.get("function")
    if isinstance(func, list):
        # Some clients emit "function": [...] (the tool_calls array shape); take
        # the first element so we don't later call .get() on a list and crash
        # with "'list' object has no attribute 'get'".
        func = func[0] if func and isinstance(func[0], dict) else None
    if isinstance(func, dict):
        name = func.get("name") or func.get("action")
        args = func.get("arguments")
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except Exception:
                args = {"command": args}
        if isinstance(args, dict):
            obj.update(args)
        if name:
            obj["@type"] = name
            obj["action"] = name
        obj.pop("function", None)
        obj.pop("type", None)
        obj.pop("id", None)

    # Hoist common nested payload keys (incl. 'params', used by some clients)
    for nest_key in ("arguments", "payload", "args", "json", "tool_call", "parameters", "request", "params"):
        if nest_key in obj and isinstance(obj[nest_key], dict):
            nested_data = obj.pop(nest_key)
            if "action" in nested_data and "action" in obj:
                obj_act_norm = re.sub(r'[\s_]+', '', str(obj["action"])).lower()
                nest_act_norm = re.sub(r'[\s_]+', '', str(nested_data["action"])).lower()
                if (obj_act_norm in ALLOWED_TOOLS or obj_act_norm.endswith("request")) and nest_act_norm not in ALLOWED_TOOLS:
                    device_verb = nested_data.pop("action")
                    obj.update(nested_data)
                    obj["sub_action"] = device_verb
                    obj["device_action"] = device_verb
                    continue
            obj.update(nested_data)

    # Last-resort: pull command/commands out of any deeper nesting so the shell
    # handler never sees "Neither 'command' nor 'commands' provided".
    for key in ("command", "commands"):
        if key not in obj:
            _found = _deep_find(obj, key)
            if _found is not None:
                obj[key] = _found

    # Normalize path-like keys to file_path for write/read schemas
    if "file_path" not in obj:
        for pk in ("path", "relative_path", "filepath"):
            if pk in obj:
                obj["file_path"] = obj.pop(pk)
                break

    # Prioritize tool class name from discriminator over device verb action
    promote_tool_discriminator(obj, lambda n: n in ALLOWED_TOOLS or n.endswith("request"))

    # Set action from any known discriminator
    if "action" not in obj:
        if "@type" in obj:
            obj["action"] = obj["@type"]
        elif "tool" in obj and isinstance(obj["tool"], str):
            obj["action"] = obj["tool"]
        elif "type" in obj and isinstance(obj["type"], str) and obj["type"] not in ("function",):
            obj["action"] = obj["type"]

    # Infer action from payload shape when no discriminator exists
    if "action" not in obj:
        if "command" in obj or "shell" in obj:
            obj["action"] = "WorkspaceShellRequest"
        elif "chunks" in obj or ("old_text" in obj and "new_text" in obj):
            obj["action"] = "WorkspaceFilePatchRequest"
        elif "content" in obj and ("path" in obj or "relative_path" in obj or "file_path" in obj):
            obj["action"] = "WorkspaceFileWriteRequest"
        elif "path" in obj or "relative_path" in obj or "file_path" in obj:
            obj["action"] = "WorkspaceFileReadRequest"
        elif "query" in obj and ("repo_url" in obj or "workspace_id" in obj):
            obj["action"] = "GitOperationRequest"

    # --- STRUCTURAL VALIDATION (RC: reject malformed tool calls, do NOT execute) ---
    # Observed live: with a truncated generation the model emitted e.g.
    #   {"file_path":":", "envdiff":"/core.py", "content":":", ...}  (a flat bag-of-
    #   words dict). The old code accepted it (content is truthy; file_path is a
    #   non-empty string) and executed a write to path ":", poisoning the
    #   workspace with garbage and never producing a real file, so the mission
    #   looped re-emitting garbage instead of converging. A tool call this broken
    #   must be rejected (return None) so the agent loop steers the model to
    #   re-emit a well-formed call rather than acting on nonsense.
    if not _valid_structured_tool(obj):
        return None

    return obj if obj.get("action") else None


# Valid git verbs accepted by the GitOperationRequest schema (both the gateway
# and execution copies share this exact set).
_GIT_VALID_ACTIONS = {
    "status", "diff", "add", "commit", "pull", "push", "log", "fetch",
    "reset", "branch", "checkout", "clean", "show", "init", "remote",
    "remote_add", "repo_create", "repo_clone", "gh_noop",
}

# Tool-type names that should never be forwarded as the git `action` verb.
_GIT_TOOL_TYPE_NAMES = {"gitoperationrequest", "gitoperation", "gitop", "git"}


def _normalize_git_payload_action(payload: dict) -> dict:
    """Guarantee a GitOperationRequest payload carries a VALID git verb.

    The model sometimes emits the tool call with the `action` field set to the
    tool *type* name (``"GitOperationRequest"``) instead of the actual git verb
    (``add``/``commit``/...). That produces a 422 from the execution service.

    This resolves it by:
      1. accepting any verb already present and valid,
      2. promoting an explicit verb carried in ``git_action``/``operation``/outer
         ``action`` when the current value is only the tool type name,
      3. inferring the verb from payload shape (commit_message -> commit, etc.),
      4. falling back to a harmless ``status`` (read-only) when nothing else fits,
         so the call never 422s and the model gets real feedback instead of a
         schema crash.
    """
    if not isinstance(payload, dict):
        return payload

    # Normalize repo-visibility flags regardless of verb resolution below:
    # models routinely emit `isPrivate`/`public`/`visibility` and the schema
    # silently ignores unknown keys, which would otherwise create a PUBLIC repo.
    _normalize_git_visibility(payload)

    raw = payload.get("action")
    current = str(raw).strip().lower() if raw is not None else ""
    outer_action = str(payload.get("_outer_action") or "").strip().lower()

    # Already a valid verb; nothing more to do.
    if current in _GIT_VALID_ACTIONS:
        return payload

    # The current value is the tool type name (or empty). Try to find the real
    # verb from other fields the model may have used.
    candidates = [
        payload.get("git_action"),
        payload.get("operation"),
        outer_action,
    ]
    for cand in candidates:
        cand = str(cand).strip().lower() if cand is not None else ""
        if cand in _GIT_VALID_ACTIONS:
            payload["action"] = cand
            return payload
        # e.g. "git_commit" / "GitOperationRequest:commit"
        if cand and ":" in cand:
            tail = cand.rsplit(":", 1)[-1]
            if tail in _GIT_VALID_ACTIONS:
                payload["action"] = tail
                return payload
        if cand.startswith("git_") and cand[4:] in _GIT_VALID_ACTIONS:
            payload["action"] = cand[4:]
            return payload

    # Infer from payload shape.
    if payload.get("commit_message") or payload.get("message"):
        payload["action"] = "commit"
    elif payload.get("source_path") or (payload.get("repo_url") and payload.get("repo_name")):
        payload["action"] = "repo_create"
    elif payload.get("remote_name") and payload.get("repo_url"):
        payload["action"] = "remote_add"
    elif payload.get("log_count") is not None:
        payload["action"] = "log"
    elif payload.get("repo_url") and not payload.get("repo_name"):
        payload["action"] = "remote_add"
    else:
        # Safe read-only default so the step still executes and the model can
        # self-correct rather than the whole mission aborting on a 422.
        payload["action"] = "status"

    return payload


# Field names (besides the canonical `private`) the model may use to express
# repository visibility.
_VISIBILITY_KEYS = ("isPrivate", "is_private", "isPublic", "is_public", "public", "visibility")


def _normalize_git_visibility(payload: dict) -> None:
    """Coerce repo-visibility variants into the handler's ``private`` bool."""
    if not isinstance(payload, dict):
        return
    action = str(payload.get("action") or "").strip().lower()
    if action not in ("repo_create", "remote_add"):
        return

    # Canonical `private` already present and not None -> respect it.
    if "private" in payload and payload["private"] is not None:
        explicit = payload["private"]
        payload["private"] = bool(explicit) if not isinstance(explicit, str) else explicit.strip().lower() not in ("false", "0", "no", "public")
        return

    # `public: true` => private False; `public: false` => private True.
    if "public" in payload and payload["public"] is not None:
        pub = payload["public"]
        is_public = bool(pub) if not isinstance(pub, str) else pub.strip().lower() not in ("false", "0", "no")
        payload["private"] = not is_public
        return

    # `isPrivate` / `is_private` => direct bool.
    for key in ("isPrivate", "is_private"):
        if key in payload and payload[key] is not None:
            val = payload[key]
            payload["private"] = bool(val) if not isinstance(val, str) else val.strip().lower() not in ("false", "0", "no")
            return

    # `visibility`: "private"|"internal"|"public".
    if "visibility" in payload and payload["visibility"] is not None:
        vis = str(payload["visibility"]).strip().lower()
        payload["private"] = vis != "public"
        return


def _extract_tool_candidates(text: str) -> list:
    """Collect all plausible tool-call dicts from arbitrary model output."""
    candidates: list = []

    # OpenAI-style {"tool_calls": [{"function": {"name":..., "arguments":...}}]}
    tc = re.search(r'"tool_calls"\s*:\s*\[(.*?)\]', text, re.DOTALL)
    if tc:
        block = tc.group(1)
        for fn in re.finditer(r'"function"\s*:\s*\{.*?\}', block, re.DOTALL):
            try:
                candidates.append(json.loads(fn.group(0)))
            except Exception:
                name = re.search(r'"name"\s*:\s*"([^"]+)"', fn.group(0))
                args = re.search(r'"arguments"\s*:\s*(\{.*?\}|\"[^\"]*\")', fn.group(0), re.DOTALL)
                d = {}
                if name:
                    d["function"] = {"name": name.group(1)}
                if args:
                    raw = args.group(1)
                    if raw.startswith('"'):
                        d["function"] = {**d.get("function", {}), "arguments": raw.strip('"')}
                    else:
                        with contextlib.suppress(Exception):
                            d["function"] = {**d.get("function", {}), "arguments": json.loads(raw)}
                if d:
                    candidates.append({"type": "function", **d})

    # XML-style <tool_call><function=NAME><parameter=KEY>VAL</parameter></tool_call>
    for m in re.finditer(r"<tool_call>(.*?)</tool_call>", text, re.DOTALL):
        block = m.group(1)
        func_m = re.search(r"<function=([^>]+)>", block)
        if func_m:
            params: dict = {}
            for pm in re.finditer(r"<parameter=([^>]+)>(.*?)</parameter>", block, re.DOTALL):
                params[pm.group(1).strip()] = pm.group(2).strip()
            candidates.append({"@type": func_m.group(1).strip(), **params})

    # Qwen-style <tool_code>JSON</tool_code> tags
    for m in re.finditer(r"<tool_code>\s*(.*?)\s*</tool_code>", text, re.DOTALL):
        inner = m.group(1).strip()
        if inner:
            with contextlib.suppress(Exception):
                parsed = json.loads(inner)
                if isinstance(parsed, dict):
                    candidates.append(parsed)

    # GGUF text-protocol: call:default_api:ToolName{...} or call:ToolName{...}
    for m in re.finditer(r"call:(?:default_api:)?([A-Za-z][A-Za-z0-9_]*)\s*\{", text):
        name = m.group(1)
        start = m.end() - 1
        depth = 0
        end = None
        for i in range(start, min(len(text), start + 4000)):
            ch = text[i]
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    end = i + 1
                    break
        raw = text[start:end] if end else "{}"
        with contextlib.suppress(Exception):
            args = json.loads(raw)
            if isinstance(args, dict):
                candidates.append({"action": name, "payload": args})

    # Any JSON object carrying a tool discriminator (@type/action/tool/type)
    for m in re.finditer(r'\{\s*"(@type|action|tool|type)"\s*:\s*"[^"]+"[^}]*\}', text, re.DOTALL):
        with contextlib.suppress(Exception):
            candidates.append(json.loads(m.group(0)))

    # Brace-depth tracking (handles bare dicts and arrays)
    result = _extract_json_with_brace_depth(text)
    if isinstance(result, dict):
        candidates.append(result)
    elif isinstance(result, list):
        candidates.extend([i for i in result if isinstance(i, dict)])

    return candidates


# Cap on how many times the JSON-repair fallback may recurse. Without this, a
# persistently-unparseable model output (common with the local 35B model) drove
# unbounded recursion and a RecursionError that killed the entire mission job
# before any tool action (e.g. a git commit/push) could run.
_EXTRACT_MAX_REPAIR_DEPTH = 8

_JSON_PARSE_FAILED = object()
_EXTRACT_BLOCKED = object()


def _strip_trailing_commas(text: str) -> str:
    """Remove commas before a closing bracket/brace (a common LLM JSON slip)."""
    return re.sub(r",\s*([\]}])", r"\1", text)


def _close_truncated_json(text: str) -> str:
    """Close a truncated JSON object/array by appending missing brackets.

    String-aware: brackets inside string values (file content, code) are ignored,
    and a dangling backslash plus an open string are closed before the brackets.
    """
    in_string = False
    escaped = False
    stack: list[str] = []
    for ch in text:
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch in "[{":
            stack.append(ch)
        elif ch in "]}" and stack:
            stack.pop()
    if not stack and not in_string:
        return text
    out = text
    if in_string:
        if out.endswith("\\") and not out.endswith("\\\\"):
            out = out[:-1]
        out += '"'
    out += "".join("]" if opener == "[" else "}" for opener in reversed(stack))
    return out


_TEXT_VALUE_KEYS = frozenset({
    "content",
    "old_text",
    "new_text",
    "target_content",
    "replacement_content",
    "command",
    "commands",
    "query",
    "url",
    "text",
    "code",
    "message",
    "description",
    "prompt",
    "body",
    "markdown",
})

_KEY_VALUE_START_RE = re.compile(r'"(?P<key>[A-Za-z_@][A-Za-z0-9_@]*)"\s*:\s*"')
_STRUCTURAL_TAIL_RE = re.compile(r"\s*(?:,\s*(?:\"[A-Za-z_@][A-Za-z0-9_@]*\"\s*:|[}\]])\s*|[}\]]|$)")


def _escape_quotes_in_text_values(text: str) -> str:
    """Escape unescaped ASCII quotes inside known free-text JSON string values.

    A model writing prose such as ``He said "rejoice" today`` inside
    ``new_text`` produces JSON that no strict parser accepts, yet the intended
    call is unmistakable. Only values of known free-text keys are touched, and
    a quote is treated as the closing quote only when the text after it is a
    real JSON structural tail (``, "another_key":`` or ``}``/``]``/end). If a
    value has no unambiguous closing quote the whole text is returned unchanged
    so the caller reports the exact parse error instead of guessing.
    """
    if not text:
        return text
    out: list[str] = []
    cursor = 0
    search_from = 0
    while True:
        match = _KEY_VALUE_START_RE.search(text, search_from)
        if not match:
            break
        if match.group("key") not in _TEXT_VALUE_KEYS:
            # Skip this key's (well-formed or not) simple value.
            search_from = match.end()
            continue
        start = match.end()
        closing = -1
        index = start
        escaped = False
        while index < len(text):
            ch = text[index]
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"' and _STRUCTURAL_TAIL_RE.match(text, index + 1):
                closing = index
                break
            index += 1
        if closing == -1:
            # No unambiguous end: never rewrite a value by guesswork.
            return text
        raw = text[start:closing]
        escaped_raw: list[str] = []
        inner_escaped = False
        for ch in raw:
            if inner_escaped:
                escaped_raw.append(ch)
                inner_escaped = False
            elif ch == "\\":
                escaped_raw.append(ch)
                inner_escaped = True
            elif ch == '"':
                escaped_raw.append('\\"')
            else:
                escaped_raw.append(ch)
        out.append(text[cursor:start])
        out.append("".join(escaped_raw))
        cursor = closing
        search_from = closing + 1
    if not out:
        return text
    out.append(text[cursor:])
    return "".join(out)


def _tolerant_json_loads(text: str, *, meta: dict | None = None):
    """Parse JSON with the repairs Raven needs in practice.

    Tries strict JSON, trailing-comma stripping, escaping raw control characters
    inside strings, escaping unescaped quotes in known free-text values, and
    closing a truncated object/array. ``strict=False`` lets raw control
    characters (newlines, tabs) through where the escape repair could not see
    them. Returns ``_JSON_PARSE_FAILED`` (not ``None``) when nothing parses, so
    a valid JSON ``null`` cannot be confused with failure.

    When ``meta`` is supplied it records whether the successful attempt needed a
    *truncation* repair (closing an open string or appending a missing bracket).
    That distinction matters: a parse that only succeeds by inventing the end of
    a document must never be used to write a half-finished report.
    """
    if not isinstance(text, str) or not text.strip():
        return _JSON_PARSE_FAILED

    attempts: list[tuple[str, bool]] = []
    seen: set[str] = set()

    def add(candidate: str, truncated: bool) -> None:
        if candidate not in seen:
            seen.add(candidate)
            attempts.append((candidate, truncated))

    add(text, False)
    stripped = _strip_trailing_commas(text)
    add(stripped, False)
    quote_repaired_bases = []
    for base in (text, stripped):
        repaired = _repair_json_control_chars(base)
        add(repaired, False)
        quote_repaired = _escape_quotes_in_text_values(base)
        if quote_repaired != base:
            quote_repaired_bases.append(quote_repaired)
            add(quote_repaired, False)
            add(_repair_json_control_chars(quote_repaired), False)
        closed = _close_truncated_json(base)
        add(closed, closed != base)
        closed_repaired = _close_truncated_json(repaired)
        add(closed_repaired, closed_repaired != repaired)
        fully_repaired = _repair_json_control_chars(stripped)
        closed_fully_repaired = _close_truncated_json(fully_repaired)
        add(closed_fully_repaired, closed_fully_repaired != fully_repaired)
    for quote_repaired in quote_repaired_bases:
        closed_quote_repaired = _close_truncated_json(
            _repair_json_control_chars(quote_repaired)
        )
        add(closed_quote_repaired, closed_quote_repaired != quote_repaired)

    for attempt, truncated in attempts:
        try:
            # strict=False tolerates literal newlines/tabs inside string values;
            # a JSON object that only fails strict mode is still the call the
            # model meant.
            value = json.loads(attempt, strict=False)
        except Exception:
            continue
        if meta is not None:
            if truncated:
                meta["truncated"] = True
            meta["truncated_chars"] = max(
                len(text), int(meta.get("truncated_chars") or 0)
            )
        return value
    return _JSON_PARSE_FAILED


_JSON_ESCAPES = {
    '"': '"',
    "\\": "\\",
    "/": "/",
    "b": "\b",
    "f": "\f",
    "n": "\n",
    "r": "\r",
    "t": "\t",
}


def _unescape_json_fragment(fragment: str) -> str:
    """Decode escapes in a raw JSON string fragment, tolerating unescaped quotes."""
    out: list[str] = []
    i = 0
    length = len(fragment)
    while i < length:
        ch = fragment[i]
        if ch == "\\" and i + 1 < length:
            nxt = fragment[i + 1]
            if nxt == "u" and i + 5 < length:
                try:
                    out.append(chr(int(fragment[i + 2 : i + 6], 16)))
                    i += 6
                    continue
                except ValueError:
                    pass
            if nxt in _JSON_ESCAPES:
                out.append(_JSON_ESCAPES[nxt])
                i += 2
                continue
            out.append(nxt)
            i += 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


_WORKSPACE_WRITE_RE = re.compile(
    r'"(@type|action)"\s*:\s*"WorkspaceFileWriteRequest"',
    re.IGNORECASE,
)


def _contains_workspace_write(text: str) -> bool:
    """True when a reply is visibly trying to write a workspace file."""
    return bool(_WORKSPACE_WRITE_RE.search(text or ""))


def _reply_looks_complete(text: str) -> bool:
    """True when the reply itself ends at a closing JSON bracket.

    A parser can "succeed" on a malformed complete reply by inventing a closing
    quote or bracket. That is not the same as a reply the provider cut off: the
    model did finish, so the honest answer is the exact JSON error, not a request
    to write smaller parts. Only a reply that stops away from a closing bracket
    counts as truncated.
    """
    tail = (text or "").rstrip()
    tail = re.sub(r"```\s*$", "", tail).rstrip()
    return tail.endswith(("}", "]"))


def _workspace_write_looks_cut_off(text: str) -> bool:
    """True when a write reply failed to parse and has no closing JSON bracket.

    A complete write always ends with ``}`` (or ``]`` for an array). When the
    reply instead stops inside the report, the provider cut it off; the caller
    must ask for smaller parts rather than persist the fragment.
    """
    if not _contains_workspace_write(text):
        return False
    tail = (text or "").rstrip()
    tail = re.sub(r"```\s*$", "", tail).rstrip()
    return not tail.endswith(("}", "]"))


def _salvage_workspace_write(text: str) -> dict | None:
    """Recover a WorkspaceFileWriteRequest whose JSON is too malformed to parse.

    Big reports regularly contain raw newlines and unescaped quotes in
    ``content``. This finds the discriminator and path, then takes the raw text
    between the opening content quote and the last quote whose remainder is only
    JSON closers/commas/whitespace, decoding escapes best-effort.
    """
    if not _contains_workspace_write(text):
        return None
    match = _WORKSPACE_WRITE_RE.search(text)
    region = text[match.end():]

    path_match = re.search(r'"file_path"\s*:\s*"((?:[^"\\]|\\.)*)"', region, re.DOTALL)
    if not path_match:
        return None
    file_path = _unescape_json_fragment(path_match.group(1)).strip()
    if not file_path or file_path in (":", ".", "/"):
        return None

    content_match = re.search(r'"content"\s*:\s*"', region[path_match.end():], re.DOTALL)
    if not content_match:
        return None
    start = match.end() + path_match.end() + content_match.end()

    quotes: list[int] = []
    escaped = False
    for index in range(start, len(text)):
        ch = text[index]
        if escaped:
            escaped = False
        elif ch == "\\":
            escaped = True
        elif ch == '"':
            quotes.append(index)
    sibling_key_re = re.compile(
        r'",\s*"(?:workspace_id|local_path|action|@type|expected_sha256|overwrite|encoding|file_path|path)"\s*:',
        re.IGNORECASE,
    )
    for quote in reversed(quotes):
        tail = text[quote + 1:]
        if not re.fullmatch(r"[\s,\]\}]*", tail):
            continue
        # A complete write always has at least one closing bracket after its
        # content. Without one the reply was cut off (even if the cut happened
        # right after an internal quote in the report), so never salvage it.
        if not re.search(r"[\]}]", tail):
            continue
        raw_content = text[start:quote]
        # Trim off any leaked trailing top-level sibling key that was folded into
        # the content by an unterminated JSON string (e.g. '", "workspace_id": ...').
        leak = sibling_key_re.search(raw_content)
        if leak:
            raw_content = raw_content[: leak.start()]
        content = _unescape_json_fragment(raw_content)
        if len(content.strip()) < 5:
            return None
        return _normalize_tool(
            {
                "@type": "WorkspaceFileWriteRequest",
                "action": "WorkspaceFileWriteRequest",
                "file_path": file_path,
                "content": content,
            }
        )
    return None


_WRITE_TOOL_ACTIONS = frozenset({
    "workspacefilewriterequest",
    "workspacefilepatchrequest",
    "multifileeditrequest",
    "workspacefileappendrequest",
})
_TRUNCATION_STOP_REASONS = frozenset({"length", "max_tokens", "max_output_tokens"})


def _is_write_tool_call(call: dict | None) -> bool:
    """True when a normalized call mutates a workspace file."""
    if not isinstance(call, dict):
        return False
    action = str(call.get("action") or call.get("@type") or "").strip().lower()
    return action in _WRITE_TOOL_ACTIONS


def _is_truncation_stop_reason(reason: str | None) -> bool:
    """True when the provider said generation stopped because it hit the limit."""
    return str(reason or "").strip().lower() in _TRUNCATION_STOP_REASONS


def _mark_truncated_action(meta: dict | None, char_count: int) -> None:
    """Record that a cut-off reply carried a mutating call we refused."""
    if meta is None:
        return
    meta["truncated"] = True
    meta["truncated_action"] = True
    meta["truncated_chars"] = max(int(char_count or 0), int(meta.get("truncated_chars") or 0))


def _mark_truncated_write(meta: dict | None, char_count: int) -> None:
    """Record that this reply carried a write we refused to execute."""
    _mark_truncated_action(meta, char_count)
    if meta is None:
        return
    meta["truncated_write"] = True
    meta["write_cut_off"] = True


def _workspace_append_tool_name() -> str | None:
    """Return the append tool's canonical name only when the registry offers one."""
    if "workspacefileappendrequest" in ALLOWED_TOOLS:
        return "WorkspaceFileAppendRequest"
    return None


def _truncated_write_correction(char_count: int) -> str:
    """The exact instruction for a reply whose file write hit the output limit."""
    append_tool = _workspace_append_tool_name()
    if append_tool:
        rest = f"then the rest with {append_tool}"
    else:
        # No append tool exists in this registry: ask for several smaller files
        # rather than naming a tool the dispatcher cannot execute.
        rest = (
            "then the rest in several smaller section files "
            "(you may also extend a part with WorkspaceFilePatchRequest)"
        )
    return (
        f"Your file write was cut off after {max(0, int(char_count))} characters "
        f"(the reply hit the output limit). Your write was cut off; write one "
        f"section at a time: first part with WorkspaceFileWriteRequest, {rest}. "
        "Do not resend the whole report in one call."
    )


def _truncated_action_correction(char_count: int) -> str:
    """Correction for any mutating call recovered from a cut-off reply."""
    return (
        f"Your reply was cut off after {max(0, int(char_count))} characters "
        "(the reply hit the output limit). Only read-only calls from a cut-off "
        "reply are executed. Re-send the mutating step as a smaller, complete "
        "tool call; do not repeat the whole reply."
    )


#: How much of the failing reply is retained for diagnosis (never the whole
#: multi-hundred-KB report) and around which a JSON error is excerpted.
LAST_LLM_REPLY_MAX_CHARS = 20_000
_JSON_ERROR_EXCERPT_CHARS = 80


def _looks_like_tool_call(text: str) -> bool:
    """True when a reply is visibly *trying* to be a tool call.

    Used only to choose between the exact-error correction and the generic
    "keep working" nudge: prose that mentions no tool must not be scolded for
    malformed JSON.
    """
    stripped = (text or "").strip()
    if not stripped:
        return False
    lowered = stripped.lower()
    # A reply only counts as an intended tool call when it names a tool. Prose
    # or plain JSON data must keep the generic nudge, not be scolded for a
    # malformed call it never tried to make.
    return any(name in lowered for name in ALLOWED_TOOLS if name.endswith("request"))


def _primary_json_candidate(text: str) -> str | None:
    """The substring a JSON error should be reported against, if any."""
    fenced = re.search(r"```(?:json|JSON)?\s*(.*?)```", text, re.DOTALL)
    body = fenced.group(1) if fenced else text
    stripped = body.strip()
    if stripped.startswith("["):
        start, end = body.find("["), body.rfind("]")
        return body[start : end + 1] if end > start else body[start:]
    if stripped.startswith("{"):
        start, end = body.find("{"), body.rfind("}")
        return body[start : end + 1] if end > start else body[start:]
    first, last = body.find("["), body.rfind("]")
    if first != -1 and last > first:
        return body[first : last + 1]
    first, last = body.find("{"), body.rfind("}")
    if first != -1 and last > first:
        return body[first : last + 1]
    return None


def _json_error_excerpt(text: str, pos: int, width: int = _JSON_ERROR_EXCERPT_CHARS) -> str:
    """~80 characters of the reply around a parse error, newlines made visible."""
    start = max(0, int(pos) - width // 2)
    end = min(len(text), start + width)
    start = max(0, end - width)
    return (
        text[start:end]
        .replace("\r", "\\r")
        .replace("\n", "\\n")
        .replace("\t", "\\t")
    )


def _record_malformed_tool(
    meta: dict | None,
    problem: str,
    text: str,
    *,
    pos: int | None = None,
) -> None:
    """Attach the exact reason a clearly-intended tool call was not usable."""
    if meta is None:
        return
    meta["malformed_tool_call"] = True
    meta["malformed_error"] = problem
    if pos is not None:
        meta["malformed_excerpt"] = _json_error_excerpt(text, pos)


def _diagnose_malformed_tool(text: str, meta: dict | None) -> None:
    """Record a JSON/field error for a reply that clearly wanted a tool call.

    Runs only after every extraction/repair path failed, so the model can be told
    exactly what is wrong (JSON error with line/column and an excerpt, or the
    invalid field by name) instead of a generic "no tool call found" nudge.
    """
    if meta is None or not _looks_like_tool_call(text):
        return
    candidate = _primary_json_candidate(text)
    if not candidate:
        return
    try:
        parsed = json.loads(_strip_trailing_commas(candidate), strict=False)
    except json.JSONDecodeError as exc:
        _record_malformed_tool(
            meta,
            f"JSON error at line {exc.lineno} column {exc.colno}: {exc.msg}",
            candidate,
            pos=exc.pos,
        )
        return
    items = parsed if isinstance(parsed, list) else [parsed]
    for item in items:
        problem = _structured_tool_problem(item)
        if problem:
            _record_malformed_tool(meta, f"invalid tool call: {problem}", text)
            return
    # Parsed as JSON and either valid or not a structured call; if it were valid
    # an extractor above would have returned it, so leave the generic path alone.


def _malformed_tool_correction(meta: dict | None) -> str:
    """The exact, actionable correction for an unparseable intended call."""
    error = str((meta or {}).get("malformed_error") or "invalid tool call")
    excerpt = (meta or {}).get("malformed_excerpt")
    detail = f"{error}"
    if excerpt:
        detail += f' Near: "{excerpt}"'
    return (
        f"Your reply clearly contains a tool call, but it could not be used: "
        f"{detail}. Re-send the SAME call with valid JSON: escape every double "
        f'quote inside a string as \\" and every newline as \\n, and keep one '
        f"complete tool-call object. Do not describe it in prose."
    )


def last_llm_reply_text(
    reply: str | None,
    audit_log: list[dict] | None,
    *,
    limit: int = LAST_LLM_REPLY_MAX_CHARS,
) -> str | None:
    """The last full model reply, bounded for storage in the mission record.

    The audit log stores streamed reasoning in flushed batches, so taking only
    its last ``reasoning`` event kept the final few characters of a failed reply
    (live mission: ``'vent-v6"}\\n]'``, 11 chars) and made the failure
    undiagnosable. Prefer the complete reply text; otherwise stitch the trailing
    contiguous reasoning events back together up to ``limit``.
    """
    if reply and reply.strip():
        return reply[:limit]
    if not audit_log:
        return None
    parts: list[str] = []
    total = 0
    for event in reversed(audit_log):
        if event.get("type") != "reasoning":
            if parts:
                break
            continue
        chunk = str(event.get("data") or "")
        if not chunk:
            continue
        parts.append(chunk)
        total += len(chunk)
        if total >= limit:
            break
    if not parts:
        return None
    return "".join(reversed(parts))[-limit:]


def extract_action_json(
    text: str,
    _depth: int = 0,
    *,
    meta: dict | None = None,
    stop_reason: str | None = None,
) -> dict | None:
    """Extract and normalize the first tool call from arbitrary model output.

    ``meta`` (optional) receives ``truncated``/``truncated_write`` when a parse
    only succeeded by closing a cut-off reply. A write recovered that way is
    refused: executing it would persist half a report as if it were complete.
    ``stop_reason`` is the provider's finish reason (``length`` means cut off).
    """
    if not text:
        return None
    if meta is not None and _is_truncation_stop_reason(stop_reason):
        meta["truncated"] = True
        meta["write_cut_off"] = True
        meta["truncated_chars"] = len(text)

    text = re.sub(r"^INFO:.*?\n", "", text, flags=re.MULTILINE)
    if meta is not None:
        meta["truncated_chars"] = max(
            len(text), int(meta.get("truncated_chars") or 0)
        )

    def _accept(norm: dict | None, *, truncated: bool = False):
        """Return an executable call, or block a cut-off mutating call."""
        if not isinstance(norm, dict):
            return None
        if truncated and meta is not None:
            meta["truncated"] = True
        if (truncated or (meta is not None and meta.get("truncated"))) and not _is_read_only_call(norm):
            # A mutating call assembled with an invented closing quote/bracket is
            # a half-finished step. Only read-only calls may survive truncation.
            if _is_write_tool_call(norm):
                _mark_truncated_write(meta, len(text))
            else:
                _mark_truncated_action(meta, len(text))
            return _EXTRACT_BLOCKED
        return norm

    blocked_write = False

    # Priority 1: a fenced JSON block. Match the whole fence body and take the
    # outermost braces: a non-greedy ``\{.*?\}`` stops at the first ``}`` inside
    # report content (code blocks, examples) and hands the parser a fragment.
    for match in re.finditer(r"```(?:json|JSON)?\s*(.*?)```", text, re.DOTALL):
        body = match.group(1)
        open_at, close_at = body.find("{"), body.rfind("}")
        if open_at == -1:
            continue
        raw_object = body[open_at : close_at + 1] if close_at > open_at else body[open_at:]
        parse_meta: dict = {}
        parsed = _tolerant_json_loads(raw_object, meta=parse_meta)
        if parsed is _JSON_PARSE_FAILED:
            continue
        if (
            parse_meta.get("truncated")
            and _reply_looks_complete(text)
            and not _is_truncation_stop_reason(stop_reason)
        ):
            # The parse only succeeded by inventing a closing quote/bracket in a
            # reply that visibly ended. Do not treat that as a cut-off write.
            continue
        norm = _accept(_normalize_tool(parsed), truncated=bool(parse_meta.get("truncated")))
        if norm is _EXTRACT_BLOCKED:
            return None
        if norm:
            return norm

    # Priority 2: Collect all candidates (OpenAI tool_calls, XML, discriminator dicts, brace-depth)
    for cand in _extract_tool_candidates(text):
        norm = _accept(_normalize_tool(cand))
        if norm is _EXTRACT_BLOCKED:
            blocked_write = True
            continue
        if norm:
            return norm

    # Priority 3: Outer-most braces (legacy fallback). When the closing brace
    # never arrived, still parse the tail with the truncation-aware loader so a
    # cut-off write is identified (and refused) instead of silently ignored.
    first_brace = text.find("{")
    last_brace = text.rfind("}")
    if first_brace != -1:
        raw_object = (
            text[first_brace : last_brace + 1]
            if last_brace != -1 and last_brace > first_brace
            else text[first_brace:]
        )
        parse_meta = {}
        parsed = _tolerant_json_loads(raw_object, meta=parse_meta)
        if parsed is not _JSON_PARSE_FAILED:
            if (
                parse_meta.get("truncated")
                and _reply_looks_complete(text)
                and not _is_truncation_stop_reason(stop_reason)
            ):
                # Complete reply, malformed payload: report the exact error
                # instead of pretending the provider cut it off.
                parsed = _JSON_PARSE_FAILED
            else:
                norm = _accept(_normalize_tool(parsed), truncated=bool(parse_meta.get("truncated")))
                if norm is _EXTRACT_BLOCKED:
                    blocked_write = True
                elif norm:
                    return norm

    # Priority 3c: a large WorkspaceFileWriteRequest whose JSON is malformed
    # (raw newlines/unescaped quotes in ``content``). Recover it field-by-field
    # rather than inventing a prose write with file_path=':'.
    # Never salvage a write from a reply we already know was cut off.
    if not blocked_write and not (meta is not None and meta.get("truncated")):
        salvaged = _salvage_workspace_write(text)
        if salvaged:
            return salvaged

    # Priority 3b: Repair control chars leaked inside JSON strings (models
    # occasionally emit unescaped newlines/tabs inside a tool-call payload).
    # NOTE: _repair_json_control_chars uses re.sub, which returns a *new* string
    # object (different identity) on every match even when the replacement text
    # is identical. The previous identity check (`repaired is not text`) was
    # therefore always True, causing infinite self-recursion. Compare by CONTENT
    # (`!=`) and bound the recursion depth so an unparseable payload degrades to
    # None (the caller re-prompts) instead of crashing the mission.
    repaired = _repair_json_control_chars(text)
    if repaired and repaired != text and _depth < _EXTRACT_MAX_REPAIR_DEPTH:
        norm = extract_action_json(repaired, _depth + 1, meta=meta)
        if norm:
            return norm

    if _workspace_write_looks_cut_off(text):
        # It wants to write but the reply stops inside the file. Never let the
        # generic "unparseable" path mislabel a cut-off report as a quote/newline
        # bug; the caller needs the output-limit correction.
        _mark_truncated_write(meta, len(text))
    if not (meta is not None and (meta.get("truncated_write") or meta.get("truncated_action"))):
        _diagnose_malformed_tool(text, meta)
    return None


def extract_action_batch(
    text: str,
    *,
    meta: dict | None = None,
    stop_reason: str | None = None,
) -> list[dict] | None:
    """Extract a *batch* of tool calls (a JSON array) from model output.

    When Raven emits an array of tool-call objects (e.g. a proven multi-step
    command chain assembled from its memory/history), the whole batch is executed
    from a SINGLE inference, which is the core lever that keeps autonomous builds
    from burning 1800s re-deriving every individual step. Returns the list of
    normalized tool dicts, or ``None`` when the response is not a tool-call array.

    If ``meta`` is supplied it records truncation. A write recovered only because
    the parser closed a cut-off reply is *not* returned (writing half a report is
    worse than asking again); complete read-only calls in the same truncated array
    are still returned so useful work is not wasted. ``stop_reason`` is the
    provider's finish reason (``length`` marks the whole reply as cut off).
    """
    if not text:
        return None
    if meta is not None:
        meta["truncated_chars"] = max(len(text), int(meta.get("truncated_chars") or 0))
        if _is_truncation_stop_reason(stop_reason):
            meta["truncated"] = True
            meta["write_cut_off"] = True

    candidates: list[str] = []

    # Priority 1: fenced JSON block (```json [ ... ] ``` or ``` [ ... ] ```).
    # Match the whole fence body, not ``\[.*?\]``: a non-greedy class stops at
    # the first ``]`` inside markdown content (``[text](url)``) and hands the
    # parser a truncated array.
    for m in re.finditer(r"```(?:json|JSON)?\s*(.*?)```", text, re.DOTALL):
        body = m.group(1)
        start, end = body.find("["), body.rfind("]")
        if start != -1:
            candidates.append(body[start : end + 1] if end > start else body[start:])

    # Priority 2: a bare top-level JSON array (first '[' .. last ']')
    first = text.find("[")
    last = text.rfind("]")
    if first != -1 and last != -1 and last > first:
        candidates.append(text[first : last + 1])
    elif first != -1:
        # Truncated array (the closing bracket never arrived): let the tolerant
        # parser close it so complete members can still run. Any write recovered
        # this way is filtered out below rather than persisted half-finished.
        candidates.append(text[first:])

    blocked_write = False
    validation_problem: str | None = None
    for raw in candidates:
        parse_meta: dict = {}
        parsed = _tolerant_json_loads(raw, meta=parse_meta)
        if parsed is _JSON_PARSE_FAILED or not isinstance(parsed, list) or not parsed:
            continue
        if (
            parse_meta.get("truncated")
            and _reply_looks_complete(text)
            and not _is_truncation_stop_reason(stop_reason)
        ):
            # A visible closing bracket means the model finished; the loader only
            # succeeded by inventing structure. Fall through to the exact-error
            # diagnostics instead of calling this a cut-off write.
            continue
        truncated_repair = bool(parse_meta.get("truncated"))
        if truncated_repair and meta is not None:
            meta["truncated"] = True
        truncated_reply = truncated_repair or bool(meta is not None and meta.get("truncated"))
        batch = []
        for item in parsed:
            if not isinstance(item, dict):
                continue
            norm = _normalize_tool(item)
            if not norm or not (norm.get("action") or norm.get("@type")):
                problem = _structured_tool_problem(item)
                if problem:
                    validation_problem = validation_problem or problem
                continue
            if truncated_reply and not _is_read_only_call(norm):
                # Any mutating call assembled with an invented closing quote or
                # bracket is a cut-off step, not a complete one. Never execute it;
                # complete read-only members may still run.
                blocked_write = True
                if _is_write_tool_call(norm):
                    _mark_truncated_write(meta, len(text))
                else:
                    _mark_truncated_action(meta, len(text))
                continue
            # Structurally-valid calls only: a truncated bag-of-words stub
            # (e.g. {"file_path": ":", "content": ":"}) in a multi-call array
            # must not become batch[0], or the whole batch is rejected and the
            # valid calls that followed it are never executed.
            if _valid_structured_tool(norm):
                batch.append(norm)
        if batch:
            return batch

    # Priority 3: an array-shaped reply whose file write did not parse as JSON at
    # all (unescaped quotes/raw newlines inside content). Recover the write, but
    # never from a reply the provider or parser says was cut off.
    truncated_now = blocked_write or bool(meta is not None and meta.get("truncated"))
    if first != -1 and _contains_workspace_write(text) and not truncated_now:
        salvaged = _salvage_workspace_write(text)
        if salvaged and _valid_structured_tool(salvaged):
            log.info("[AgentLoop] Recovered a malformed WorkspaceFileWriteRequest from a batch reply.")
            return [salvaged]
    if _workspace_write_looks_cut_off(text):
        _mark_truncated_write(meta, len(text))
    if not truncated_now:
        if validation_problem:
            _record_malformed_tool(
                meta, f"invalid tool call: {validation_problem}", text
            )
        else:
            _diagnose_malformed_tool(text, meta)
    return None


#: Actions with no side effects: safe to run together. A write, shell command,
#: device command or anything not named here stays strictly sequential.
READ_ONLY_ACTIONS = frozenset({
    "workspacefilereadrequest",
    "workspacelistrequest",
    "workspacebrowserequest",
    "workspacesearchrequest",
    "workspacelintrequest",
    "codesearchrequest",
    "dockerlogsrequest",
    "dockerpsrequest",
    "websearchrequest",
    "webreadrequest",
    "webscraperrequest",
    "contextsearchrequest",
    "ragsearchrequest",
    "executionlogrequest",
    "haconfigrequest",
    "entitysearchrequest",
    "logbookrequest",
    "mediastatusrequest",
    "llminforequest",
    "storagefilereadrequest",
    "storagelistrequest",
    "biblerequest",
    "calibrerequest",
    "identityrequest",
    "weatherrequest",
    "calendarrequest",
    "listvoicesrequest",
    "audiobookshelfrequest",
    "volumeinventoryrequest",
    "redisinspectrequest",
    "sourcequoterequest",
})

#: Read-only verbs inside GitOperationRequest. `push`, `commit`, `reset`, etc.
#: are mutations and never enter the parallel path.
_READ_ONLY_GIT_VERBS = frozenset({
    "status", "diff", "log", "show", "branch", "remote", "rev-parse", "rev_parse",
    "ls-files", "ls_files", "blame", "describe", "tag_list",
})

_READ_ONLY_ENDPOINTS: dict[str, str] = {
    "workspacefilereadrequest": "/execute/workspace_file_read",
    "workspacelistrequest": "/execute/workspace_list",
    "workspacebrowserequest": "/execute/workspace_browse",
    "workspacesearchrequest": "/execute/workspace_search",
    "workspacelintrequest": "/execute/workspace_lint",
    "codesearchrequest": "/execute/code_search",
    "dockerlogsrequest": "/execute/docker_logs",
    "dockerpsrequest": "/execute/docker_logs",
    "websearchrequest": "/execute/web_search",
    "webreadrequest": "/execute/web_read",
    "webscraperrequest": "/execute/web_scraper",
    "executionlogrequest": "/execute/logs",
    "haconfigrequest": "/execute/ha_config",
    "entitysearchrequest": "/execute/entity_search",
    "logbookrequest": "/execute/ha_logbook",
    "homeeventsqueryrequest": "/execute/home_events",
    "mediastatusrequest": "/execute/media/status",
    "llminforequest": "/execute/llm/info",
    "storagefilereadrequest": "/execute/storage_file_read",
    "storagelistrequest": "/execute/storage_list",
    "biblerequest": "/execute/bible",
    "calibrerequest": "/execute/calibre",
    "identityrequest": "/execute/identity",
    "weatherrequest": "/execute/weather",
    "calendarrequest": "/execute/calendar",
    "listvoicesrequest": "/execute/list_voices",
    "audiobookshelfrequest": "/execute/audiobookshelf",
    "volumeinventoryrequest": "/execute/volumes",
    "redisinspectrequest": "/execute/redis",
}


def _normalized_action(call: dict | None) -> str:
    return str((call or {}).get("action") or (call or {}).get("@type") or "").strip().lower()


def _is_read_only_call(call: dict | None) -> bool:
    """Whether one tool call only reads: no writes, shells, or device commands."""
    action = _normalized_action(call)
    if action == "gitoperationrequest":
        payload = (call or {}).get("payload")
        payload = payload if isinstance(payload, dict) else {}
        verb = str(
            payload.get("action")
            or payload.get("sub_action")
            or (call or {}).get("sub_action")
            or (call or {}).get("device_action")
            or ""
        ).lower()
        return verb in _READ_ONLY_GIT_VERBS
    return action in READ_ONLY_ACTIONS


async def _source_quote_result(
    payload: object,
    sources: Mapping[str, str] | None,
    *,
    workspace_id: str | None = None,
    user_context: Mapping[str, Any] | None = None,
    source_files: Mapping[str, str] | None = None,
) -> dict:
    """Quote exact fetched lines, restoring persisted sources after a restart.

    Reads the in-memory store first. If the source is missing (the gateway
    restarted or the mission resumed), it re-reads ``.sources/index.json`` and
    the persisted file, then retries. The result always names the persisted file
    when one exists so WorkspaceFileReadRequest/grep can quote it too.
    """
    args = payload if isinstance(payload, dict) else {}
    store = sources if isinstance(sources, dict) else dict(sources or {})
    files = source_files if isinstance(source_files, dict) else dict(source_files or {})
    kwargs = {
        "start_line": args.get("start_line", args.get("start")),
        "end_line": args.get("end_line", args.get("end")),
        "find": args.get("find"),
        "context_lines": args.get("context_lines", 15) or 15,
    }
    source_arg = str(args.get("source") or args.get("url") or "")
    result = quote_source(store, source_arg, **kwargs)
    if str(result.get("status") or "").upper() != "SUCCESS" and workspace_id:
        try:
            files.update(await restore_sources_from_workspace(workspace_id, store, user_context))
        except Exception as exc:
            log.warning(f"[AgentLoop] SourceQuoteRequest restore failed: {exc}")
        result = quote_source(store, source_arg, **kwargs)

    result = dict(result)
    key = str(result.get("source") or "")
    file_path = files.get(key)
    if not file_path and workspace_id and key:
        try:
            index = source_store.load_index(
                await _workspace_read_raw(
            workspace_id, source_store.INDEX_PATH, user_context, quiet_not_found=True
        )
            )
            record = index.get(key)
            if record is None:
                record = next(
                    (item for item in index.values() if key in (item.get("aliases") or [])),
                    None,
                )
            if record and record.get("file"):
                file_path = str(record["file"])
                files[key] = file_path
        except Exception as exc:
            log.warning(f"[AgentLoop] SourceQuoteRequest index lookup failed: {exc}")

    message = str(result.get("message") or "")
    if result.get("quote"):
        message = f"{message}\n{result['quote']}"
    if file_path and str(result.get("status") or "").upper() == "SUCCESS":
        start = result.get("start_line")
        end = result.get("end_line")
        detail = result.get("detail") if isinstance(result.get("detail"), dict) else {}
        result["file"] = file_path
        result["file_lines"] = [start, end]
        if detail:
            result["detail"] = {**detail, "file": file_path, "file_lines": [start, end]}
        try:
            span = int(end) - int(start) + 1
        except (TypeError, ValueError):
            span = 1
        message = (
            f"{message}\nAlso at {file_path} lines L{start}-L{end}; "
            f'WorkspaceFileReadRequest(file_path="{file_path}", offset_lines={int(start) - 1}, '
            f"limit_lines={span}) reads the same text."
        )
    return {
        "action": "sourcequoterequest",
        "status": result.get("status") or "ERROR",
        "message": message,
        "detail": dict(result),
    }


def _read_only_run(calls: list[dict]) -> int:
    """Length of the leading contiguous run of read-only calls."""
    count = 0
    for call in calls:
        if not _is_read_only_call(call):
            break
        count += 1
    return count


async def _execute_read_only_group(
    calls: list[dict],
    *,
    user_context: dict | None,
    workspace_id: str | None,
    iteration: int | None = None,
    executed_signatures: dict[str, int] | None = None,
    dead_urls: set[str] | None = None,
    research_closed: bool = False,
    allow_urls: set[str] | None = None,
    allow_new_url_budget: int = 0,
    resolved_urls: Mapping[str, str] | None = None,
    sources: Mapping[str, str] | None = None,
    source_files: Mapping[str, str] | None = None,
    source_steps: Mapping[str, int] | None = None,
    host_health: HostHealth | None = None,
) -> dict[str, Any]:
    """Run a contiguous read-only batch concurrently and combine one observation.

    Mutating tools never reach here. Each call still goes to its normal service
    endpoint; the only difference is that independent reads overlap instead of
    paying their latency one after another.

    Only external web lookups are deduped. When ``executed_signatures`` is
    supplied, a WebRead/WebScrape/WebSearch call whose normalized signature
    already succeeded (or definitively 404'd) earlier this mission is not sent
    again: it gets a synthetic ERROR telling the model to use the earlier
    result. Workspace, git and shell reads are never deduped, because a code
    mission reads, edits, and then re-reads the same file.

    Within one batch, identical web calls still fetch once. A transient failure
    is not remembered, so the next batch may retry it.
    """

    current_iteration = 0 if iteration is None else iteration
    planned: list[dict[str, Any] | None] = [None] * len(calls)
    signatures_by_index: dict[int, str] = {}
    claimed_this_batch: dict[str, int] = {}
    allowed_norm = {normalize_url(url) for url in (allow_urls or set())}
    new_urls_used = 0

    for index, call in enumerate(calls):
        action = _normalized_action(call)
        payload = _call_payload(call)
        urls = _payload_urls(payload)
        if host_health is not None and action in _WEB_READ_ACTIONS:
            blocked_host = host_health.blocked_host(urls)
            if blocked_host:
                planned[index] = host_health.refusal(action, blocked_host)
                continue
        if action in _SOURCE_REUSE_ACTIONS:
            reuse = source_reuse_result(
                action,
                payload,
                sources,
                source_files=source_files,
                steps=source_steps,
                resolved_urls=resolved_urls,
            )
            if reuse is not None:
                planned[index] = reuse
                continue
        if executed_signatures is None or action not in _REPEATABLE_WEB_ACTIONS:
            continue
        signature = read_only_signature(call)
        signatures_by_index[index] = signature
        is_named_allow = bool(urls) and all(normalize_url(url) in allowed_norm for url in urls)
        grant_new = (
            research_closed
            and bool(urls)
            and not is_named_allow
            and new_urls_used < allow_new_url_budget
        )
        refusal = research_call_refusal(
            call,
            executed_signatures=executed_signatures,
            dead_urls=dead_urls or set(),
            research_closed=research_closed,
            pending_signatures=claimed_this_batch,
            allow_urls=allow_urls,
            allow_new_url=grant_new,
            resolved_urls=resolved_urls,
            source_files=source_files,
        )
        if refusal is not None:
            planned[index] = refusal
        else:
            claimed_this_batch[signature] = current_iteration
            if grant_new:
                new_urls_used += 1

    async def run_one(call: dict) -> dict[str, Any]:
        action = _normalized_action(call)
        raw_payload = call.get("payload")
        if isinstance(raw_payload, dict):
            payload = dict(raw_payload)
        else:
            payload = {
                k: v
                for k, v in call.items()
                if k not in ("action", "@type", "type", "tool", "payload")
            }
        restore_tool_sub_action(payload, call, tool_names=ALLOWED_TOOLS)
        if user_context:
            payload.setdefault("user_context", user_context)
        if workspace_id:
            payload.setdefault("workspace_id", workspace_id)
        if action == "workspacefilereadrequest":
            payload.setdefault("line_numbers", True)
            payload.setdefault("limit_lines", 300)
        if action == "sourcequoterequest":
            return await _source_quote_result(
                payload,
                sources,
                workspace_id=workspace_id,
                user_context=user_context,
                source_files=source_files,
            )
        if action in ("contextsearchrequest", "ragsearchrequest"):
            from services.gateway.config import RAG_SEARCH_MIN_SIMILARITY
            from services.gateway.tool_registry import (
                KNOWLEDGE_SEARCH_DEFAULT_K,
                KNOWLEDGE_SEARCH_MAX_K,
            )

            payload.setdefault("user_id", (user_context or {}).get("user") or "default")
            try:
                _k = int(payload.get("k") or KNOWLEDGE_SEARCH_DEFAULT_K)
            except (TypeError, ValueError):
                _k = KNOWLEDGE_SEARCH_DEFAULT_K
            payload["k"] = max(1, min(_k, KNOWLEDGE_SEARCH_MAX_K))
            payload.setdefault("min_similarity", RAG_SEARCH_MIN_SIMILARITY)
        base = RAG_SVC if action in ("contextsearchrequest", "ragsearchrequest") else EXECUTION_SVC
        endpoint = (
            "/rag/search"
            if action in ("contextsearchrequest", "ragsearchrequest")
            else _READ_ONLY_ENDPOINTS[action]
        )
        try:
            async with shared_http_client() as client:
                resp = await client.post(
                    f"{base}{endpoint}",
                    json=payload,
                    headers={"X-Internal-Secret": INTERNAL_SECRET},
                    timeout=aiohttp.ClientTimeout(total=120.0),
                )
                try:
                    body = await resp.json(content_type=None)
                except Exception:
                    body = {"message": (await resp.text())[:1000]}
                if not isinstance(body, dict):
                    body = {"message": str(body), "status": "SUCCESS" if resp.status < 400 else "ERROR"}
                return {
                    "action": action,
                    "http_status": resp.status,
                    "status": body.get("status") or ("SUCCESS" if resp.status < 400 else "ERROR"),
                    "message": body.get("message", ""),
                    "detail": body.get("detail"),
                }
        except Exception as exc:
            return {
                "action": action,
                "http_status": 0,
                "status": "ERROR",
                "message": f"{action} failed: {exc}",
            }

    async def run_or_repeat(call: dict, prebuilt: dict[str, Any] | None) -> dict[str, Any]:
        if prebuilt is not None:
            return prebuilt
        return await run_one(call)

    results = await asyncio.gather(
        *(run_or_repeat(call, planned[index]) for index, call in enumerate(calls)),
        return_exceptions=True,
    )
    clean: list[dict[str, Any]] = []
    for call, result in zip(calls, results, strict=False):
        if isinstance(result, BaseException):
            clean.append({
                "action": _normalized_action(call),
                "status": "ERROR",
                "message": f"read-only batch member failed: {result}",
            })
        else:
            clean.append(result)

    if executed_signatures is not None:
        for index, result in enumerate(clean):
            signature = signatures_by_index.get(index)
            if signature is None:
                continue
            detail = result.get("detail")
            if isinstance(detail, dict) and (
                detail.get("repeated") or detail.get("reused_source")
            ):
                continue  # synthetic repeats do not refresh the first iteration
            status = str(result.get("status") or "").upper()
            http_status = detail.get("http_status") if isinstance(detail, dict) else None
            # Remember only real success or a definitive dead page (404/410).
            # Timeouts, 429s, 5xx and auth errors must remain retryable.
            if status in ("SUCCESS", "OK") or http_status in (404, 410):
                executed_signatures[signature] = current_iteration

    if host_health is not None:
        for call, result in zip(calls, clean, strict=False):
            if _normalized_action(call) not in _WEB_READ_ACTIONS:
                continue
            detail = result.get("detail") if isinstance(result, dict) else None
            if isinstance(detail, dict) and (
                detail.get("reused_source")
                or detail.get("repeated")
                or detail.get("host_unhealthy")
            ):
                continue  # synthetic results prove nothing about host health
            host_health.observe(_payload_urls(_call_payload(call)), result)

    repeated_count = sum(
        1
        for result in clean
        if isinstance(result.get("detail"), dict) and result["detail"].get("repeated")
    )
    all_repeated = bool(clean) and repeated_count == len(clean)
    failed = [r for r in clean if str(r.get("status", "")).upper() not in ("SUCCESS", "OK")]
    return {
        "status": "SUCCESS" if not failed else "FAILURE",
        "message": f"{len(clean)} read-only tool(s) ran in parallel"
        + (f"; {len(failed)} failed" if failed else ""),
        "detail": {_BATCH_RESULTS_KEY: clean, "allow_budget_used": new_urls_used},
        "all_repeated": all_repeated,
        "repeated_count": repeated_count,
    }


def _cap_batch_members(detail: dict, total_cap: int) -> dict:
    """When *detail* contains a batch-results list, give each member a fair
    share of *total_cap*.

    Web/read results keep the HEAD (the useful part is at the front); other
    results keep the TAIL, matching the existing per-field cap behaviour for
    things like pytest output.

    Returns a NEW dict; the input *detail* is never mutated.
    """
    import copy as _copy
    members = detail.get(_BATCH_RESULTS_KEY)
    if not isinstance(members, list) or not members:
        return _copy.deepcopy(detail)

    per_member_cap = max(1500, (total_cap - 1000) // len(members))

    def _truncate(s: str, prefer_head: bool) -> str:
        if len(s) <= per_member_cap:
            return s
        if prefer_head:
            return s[:per_member_cap] + "...[TRUNCATED]..."
        return "...[TRUNCATED HEAD]...\n" + s[-per_member_cap:]

    _web_read_actions = frozenset({
        "websearchrequest", "webreadrequest", "webscraperequest", "webscraperrequest",
    })
    safe_detail = _copy.deepcopy(detail)
    safe_members = safe_detail.get(_BATCH_RESULTS_KEY)
    for m in safe_members:
        if not isinstance(m, dict):
            continue
        is_web_read = str(m.get("action") or "").lower() in _web_read_actions
        # message field
        msg = m.get("message")
        if msg and isinstance(msg, str) and len(msg) > per_member_cap:
            m["message"] = _truncate(msg, prefer_head=is_web_read)
        # detail sub-fields: cap every string value, and handle list values
        member_detail = m.get("detail")
        if isinstance(member_detail, dict):
            for key in list(member_detail.keys()):
                val = member_detail[key]
                if isinstance(val, str) and len(val) > per_member_cap:
                    member_detail[key] = _truncate(val, prefer_head=is_web_read)
                elif isinstance(val, list):
                    # Keep items from the front while budget stays within cap
                    kept: list = []
                    for item in val:
                        candidate = [*kept, item]
                        if len(json.dumps(candidate)) <= per_member_cap:
                            kept.append(item)
                        else:
                            break
                    dropped = len(val) - len(kept)
                    if dropped > 0:
                        kept.append(
                            f"...[{dropped} more results truncated]..."
                        )
                    member_detail[key] = kept
    return safe_detail


def _no_consecutive_user(messages: list[dict]) -> list[dict]:
    """Merge back-to-back user messages so chat templates never receive two."""
    out: list[dict] = []
    for message in messages:
        if (
            out
            and message.get("role") == "user"
            and out[-1].get("role") == "user"
        ):
            merged = dict(out[-1])
            merged["content"] = f"{merged.get('content', '')}\n\n{message.get('content', '')}"
            out[-1] = merged
        else:
            out.append(message)
    return out


def _next_batch_step(pending_batch: list[dict]) -> tuple[bool, dict | None]:
    """Pop the next step of an in-flight batched command chain.

    Returns ``(skip_inference, tool_data)``. When the queue is non-empty the next
    tool is dequeued and the caller must SKIP the LLM inference; the whole chain
    is driven by a single reasoning cycle. When empty, ``(False, None)`` signals a
    normal inference turn. Extracted from the agent loop so the queue semantics are
    unit-testable without standing up the full loop.
    """
    if pending_batch:
        return True, pending_batch.pop(0)
    return False, None


def event_text(data: Any) -> str:
    """The text to store for one audit-log event.

    Providers stream content parts (``{"type": "content", "text": ...}``) through
    the same callback that everything else uses for plain strings. Written
    through uncoerced, that object reached the live trace reader and crashed the
    whole panel with React error #31 ("objects are not valid as a React child")
    the moment a mission streamed its first token. The shape is flattened here --
    where it can be tested -- rather than at each call site, and anything that is
    neither a string nor a content part is stringified rather than dropped, so an
    unknown shape is visible in the log instead of silently missing from it.
    """
    if isinstance(data, str):
        return data
    if isinstance(data, dict):
        text = data.get("text")
        if isinstance(text, str):
            return text
    return str(data)


def mission_inference_options(
    vram_params: dict[str, Any],
    *,
    mission_thinks: bool,
    show_thinking: bool = False,
) -> dict[str, Any]:
    """Options for one Raven mission inference, pure enough to unit-test.

    With ``THINKING_HARNESSES`` unset this is byte-for-byte the old option set,
    so the provider still forces reasoning off. When Raven is configured, the
    harness is identified and hidden reasoning is captured for the workspace
    event log; the caller's ``show_thinking`` never controls the model's budget.
    """
    options: dict[str, Any] = {
        **vram_params,
        "reasoning_effort": reff.for_harness("raven"),
        "slot_wait_timeout": 300,
    }
    if mission_thinks:
        options.update({
            "harness": "raven",
            "enable_thinking": True,
            "include_reasoning": True,
            "capture_thinking": True,
            "show_thinking": show_thinking,
        })
    return options


def _is_capacity_busy_error(error: BaseException) -> bool:
    """True when the local model server refused a call due to busy slots or a benchmark."""
    text = str(error or "").lower()
    if any(
        token in text
        for token in (
            "benchmark_busy",
            "running a benchmark",
            "queue_timeout",
            "no slots available",
            "no llama-server slots",
            "model is currently loading",
            "waiting for model",
        )
    ):
        return True
    return bool(re.search(r"\bhttp\s+(?:429|503)\b", text) and ("slot" in text or "busy" in text or "benchmark" in text))


def _mission_phase_options(*, include_reasoning: bool = False, **base: Any) -> dict[str, Any]:
    """Options for Raven's short plan/summary/reflection utility calls.

    Unlike the main mission inference, these calls always force thinking off:
    a reasoning model can spend the whole 512-token / 30-second budget on hidden
    thinking and return empty content, losing the plan, summary or lesson.
    ``THINKING_HARNESSES`` never changes this option set; reasoning stays on
    only for the main mission step inference.
    """
    options = dict(base)
    options["enable_thinking"] = False
    options.setdefault("queue_timeout", float(options.get("slot_wait_timeout") or 120.0))
    options.setdefault("request_source", "shared-llm/raven-phase")
    if include_reasoning:
        options["include_reasoning"] = False
    return options


def compose_timeout_partial_result(
    successful_tool_calls: int,
    action_log: list[str],
    written_files: set[str],
    verified_files: set[str],
    max_steps: int = 8,
) -> str:
    """Build a meaningful partial-result summary when a mission hard-times-out.

    The raw final model response at timeout may be an internal batch-continuation
    placeholder ("[batch] <tool>") or empty; neither tells the user what actually
    got done. Compose a readable summary from the real progress signals the loop
    tracks: verified/written workspace artifacts and the recent action log.
    """
    artifacts = sorted(verified_files | written_files)
    steps = (
        [ln for ln in action_log[-max_steps:] if ln.strip() and not ln.strip().startswith("ITERATION")]
        if action_log else []
    )
    parts = [f"{successful_tool_calls} tool call(s) completed across {len(action_log)} logged step(s)."]
    if artifacts:
        parts.append("Produced artifacts: " + ", ".join(a[:120] for a in artifacts[:8]))
    if steps:
        parts.append("Recent actions:\n" + "\n".join(f"- {s[:200]}" for s in steps))
    return "\n".join(parts)


def _repair_json_control_chars(text: str) -> str:
    """Escape raw newlines/tabs/carriage-returns that leaked inside JSON string
    values so ``json.loads`` can parse otherwise-valid tool-call payloads.

    Only string *contents* are touched (matched between unescaped quotes), so
    structural whitespace outside strings is left intact. Best-effort only;
    callers must still validate the result.
    """
    def _esc_quoted(m: "re.Match[str]") -> str:
        s = m.group(0)
        # Protect any already-escaped sequences before inserting new escapes.
        s = s.replace("\\\\", "\x00")  # placeholder for a literal backslash
        s = s.replace("\\n", "\x01").replace("\\t", "\x02").replace("\\r", "\x03")
        s = s.replace("\n", "\\n").replace("\t", "\\t").replace("\r", "\\r")
        # restore protected escapes
        s = s.replace("\x01", "\\n").replace("\x02", "\\t").replace("\x03", "\\r")
        s = s.replace("\x00", "\\\\")
        return s

    return re.sub(r'"[^"\\]*(?:\\.[^"\\]*)*"', _esc_quoted, text)


# --- HARNESS GUARDS (patterns borrowed from OpenCode-orchestrator / Hermes) ---
# These are pure functions so the gating logic can be unit-tested without a live
# model or any downstream service.

# Payload keys that are volatile or per-call and must NOT be part of a tool's
# signature: they differ between identical calls and would hide real repetition.
_SIG_VOLATILE_KEYS = {"user_context", "action", "@type", "type", "tool"}


def _payload_signature_digest(payload: dict) -> str:
    """Short stable digest of a payload that carries no identifying key.

    Used as the signature tail for tools keyed by something other than the
    known path/command/query fields (e.g. WebReadRequest keyed by `url`).
    Volatile and per-call keys are dropped first so two calls that differ only
    in them produce identical signatures. A payload left with nothing (missing,
    empty, or only volatile keys) has the empty tail, as it did before.
    """
    cleaned = {
        k: v
        for k, v in payload.items()
        if k not in _SIG_VOLATILE_KEYS
        and not str(k).startswith("_")
        and v not in (None, "", [], {})
    }
    if not cleaned:
        # Nothing identifies the call, so there is nothing to tell it apart by:
        # keep the empty tail every such call had before the digest existed.
        return ""
    canonical = json.dumps(cleaned, sort_keys=True, default=str)
    return hashlib.sha1(canonical.encode("utf-8")).hexdigest()[:12]


_PAGINATED_READ_ACTIONS = frozenset({
    "workspacefilereadrequest",
    "storagefilereadrequest",
    "workspacebrowserequest",
    "sourcequoterequest",
})
_PAGINATION_KEYS = ("offset_lines", "limit_lines", "start_line", "end_line", "offset", "limit")


def action_signature(action_name: str, payload: dict | None) -> str:
    """Stable signature of a dispatched tool action for repetition detection.

    Combines the canonical action name with the most identifying payload field
    (file path, shell command, query, or URL) so the loop can tell apart calls
    that touch different targets, which matters for stagnation checks.
    When the payload carries none of the known identifying keys, fall back to a
    short digest of the canonical payload (volatile keys removed) so tools
    keyed by anything else still get distinct, stable signatures instead of all
    collapsing to ``<action>::''``.
    """
    action_name = (action_name or "").lower()
    if not isinstance(payload, dict):
        payload = {}
    key = (
        payload.get("file_path")
        or payload.get("path")
        or payload.get("relative_path")
        or payload.get("command")
        or payload.get("commands")
        or payload.get("query")
        or payload.get("url")
        or payload.get("urls")
        or ""
    )
    if isinstance(key, (list, tuple)):
        key = " ".join(str(k) for k in key)
    base = f"{action_name}::{key!r}" if key else f"{action_name}::{_payload_signature_digest(payload)!r}"

    if action_name in _PAGINATED_READ_ACTIONS:
        extra: dict[str, object] = {}
        if action_name == "workspacebrowserequest":
            target_workspace_id = payload.get("target_workspace_id")
            if target_workspace_id:
                extra["target_workspace_id"] = target_workspace_id
            sub_action = payload.get("sub_action") or payload.get("action")
            if sub_action and str(sub_action).lower() != action_name:
                extra["sub_action"] = str(sub_action).lower()
        for k in _PAGINATION_KEYS:
            if payload.get(k) is not None:
                extra[k] = payload[k]
        if extra:
            suffix = ",".join(f"{k}={extra[k]}" for k in extra)
            return f"{base}@{suffix}"
    return base


def detect_repetitive_failure(recent: list[tuple[str, bool]], window: int = 3) -> bool:
    """True when the last ``window`` actions share one signature and ALL failed.

    Mirrors OpenCode-orchestrator stagnation detection: stop blind retries once
    the same step keeps failing and escalate instead of looping forever.
    """
    if len(recent) < window:
        return False
    last = recent[-window:]
    sigs = {sig for sig, _ in last}
    return len(sigs) == 1 and all(not ok for _, ok in last)


def detect_repetitive_action(recent: list[tuple[str, bool]], window: int = 8) -> bool:
    """True when the last ``window`` actions share ONE signature (success OR fail).

    Catches an agent "stuck in a loop" that repeats the same step without making
    distinct progress, even when every call succeeds (e.g. re-running the same
    read-only command 20 times). Used to allow long missions while still halting
    runaway repetition.
    """
    if len(recent) < window:
        return False
    last = recent[-window:]
    return len({sig for sig, _ in last}) == 1


#: The mission-loop detector looks at this many recent tool calls...
MISSION_LOOP_WINDOW = 16
#: ...and calls it a loop when one read-only or failing call recurs this often,
MISSION_LOOP_SAME_CALL = 5
#: or when one error comes back this often, whatever call produced it.
MISSION_LOOP_SAME_ERROR = 4
#: Writes are allowed to recur (edit, test, edit again is normal work).
_MUTATING_ACTIONS = ("workspacefilewriterequest", "workspacefilepatchrequest", "gitoperationrequest")


def error_digest(exec_data: object) -> str:
    """A short, stable form of a tool error, so the same error is recognised again.

    Digits are folded (line numbers, ports, counts change between attempts) and
    whitespace collapsed; only the first 120 characters count.
    """
    if not isinstance(exec_data, dict):
        return ""
    message = str(exec_data.get("message") or exec_data.get("error") or exec_data.get("stderr") or "")
    message = re.sub(r"\d+", "N", message)
    return re.sub(r"\s+", " ", message).strip()[:120]


def detect_mission_loop(
    history: list[tuple[str, bool, str]],
    *,
    window: int = MISSION_LOOP_WINDOW,
    same_call: int = MISSION_LOOP_SAME_CALL,
    same_error: int = MISSION_LOOP_SAME_ERROR,
) -> str | None:
    """``"looping: <call or error> repeated N times"`` when a mission goes round in circles.

    ``history`` holds ``(signature, succeeded, error_digest)`` per tool call.
    Unlike :func:`detect_repetitive_action` the repeats need not be
    consecutive: alternating between two dead ends (read, fail, read, fail) is
    the loop that used to run all the way to the iteration cap. A shared error
    alone is not enough when three or more different calls produced it (many
    unsuccessful searches share a content-free "exit code" message): that is
    exploration, unless one call alone repeated the error ``same_error`` times.
    """
    recent = history[-window:]
    calls: dict[str, int] = {}
    for sig, ok, _err in recent:
        if ok and sig.split("::", 1)[0] in _MUTATING_ACTIONS:
            continue
        calls[sig] = calls.get(sig, 0) + 1
    if calls:
        sig, count = max(calls.items(), key=lambda item: item[1])
        if count >= same_call:
            return f"looping: {sig[:120]} repeated {count} times"
    errors: dict[str, dict[str, int]] = {}
    for sig, ok, err in recent:
        if not ok and err:
            per_sig = errors.setdefault(err, {})
            per_sig[sig] = per_sig.get(sig, 0) + 1
    for err, per_sig in errors.items():
        count = sum(per_sig.values())
        if count < same_error:
            continue
        # A dead end retried, or two alternating dead ends, is a loop. Three or
        # more different calls sharing a generic error are exploration.
        if max(per_sig.values()) >= same_error or len(per_sig) <= 2:
            return f"looping: error '{err[:80]}' repeated {count} times"
    return None


def _loop_reason_family(reason: str | None) -> str | None:
    if not reason:
        return None
    match = re.match(r"looping: (.+) repeated \d+ times$", reason)
    return match.group(1) if match else reason


def post_nudge_loop_reason(
    loop_history: list[tuple[str, bool, str]],
    nudged_at: int,
    nudged_reason: str | None,
) -> str | None:
    """Return the post-nudge loop reason that should stop a mission, or None.

    After a nudge, only stop when the post-nudge slice shows a genuine loop:
    either the same call/error family that was nudged repeats at the strict
    post-nudge threshold, or a different non-mutating call repeats 3 times /
    a different error repeats 2 times. Always returns the post-nudge reason,
    never the stale pre-nudge reason.
    """
    post_reason = detect_mission_loop(
        loop_history[nudged_at:],
        same_call=2,
        same_error=2,
    )
    if not post_reason:
        return None
    post_family = _loop_reason_family(post_reason)
    nudged_family = _loop_reason_family(nudged_reason)
    if post_family == nudged_family:
        return post_reason
    # Different family: errors still stop at 2; calls require 3 repeats.
    if post_family and post_family.startswith("error '"):
        return post_reason
    count_match = re.search(r" repeated (\d+) times$", post_reason)
    if count_match and int(count_match.group(1)) >= 3:
        return post_reason
    stricter = detect_mission_loop(
        loop_history[nudged_at:],
        same_call=3,
        same_error=2,
    )
    if not stricter:
        return None
    stricter_family = _loop_reason_family(stricter)
    if stricter_family == post_family or (stricter_family and stricter_family.startswith("error '")):
        return stricter
    return None


# Shell commands that carry no git intent and are safe to drop when they appear
# alongside intercepted git/gh ops (they only echo status / change dir).
_SHELL_NOISE_CMDS = {
    "true", "false", ":", "echo", "cat", "head", "tail", "less", "wc", "sort",
    "tee", "printf", "pwd", "ls", "sleep", "cd", "touch", "mkdir", "test", "[",
}


def _translate_shell_to_git_op(cmd: str) -> list[dict] | None:
    """Intercept RAW workspace-shell git/gh commands and re-route them through the
    credentialed, guard-railed ``GitOperationRequest`` tool.

    Returns a list of GitOperationRequest-compatible payload dicts (one per
    git/gh sub-command, so ``&&``/``;``/``||``-chained pipelines like
    ``git init && git remote add origin <url> && git fetch`` are fully honored),
    or ``None`` to let the command run as an ordinary shell command.

    Why: the autonomous loop's shell has NO git credentials, so a model that
    forgets to use the git tool and instead runs ``git push`` (or ``gh repo
    create``) in the shell can never authenticate and silently fails to publish.
    This is the durable backstop: even a flailing model gets correct,
    token-injected, per-workspace-scoped git behavior.
    """
    if not isinstance(cmd, str) or not cmd.strip():
        return None

    # `gh` runs NATIVELY inside the workspace sandbox. The sandbox has the `gh`
    # CLI installed and receives the user's GITHUB_TOKEN (and GIT_TOKEN) injected
    # into its environment at exec time, so `gh repo create`, `gh pr`, `gh api`,
    # etc. work directly in the shell. We must NOT intercept/route `gh`; the old
    # backstop assumed no `gh` binary and no-op'd every `gh` command, which broke
    # agent git/GitHub workflows. If the pipeline contains any `gh` command, run
    # the WHOLE pipeline as a native shell command (git, if present alongside,
    # authenticates via the injected token + git-credential helper).
    _gh_norm = re.sub(r"^\s*sudo\s+", "", cmd).strip()
    for _gh_piece in re.split(r"\s*(?:\|\||&&|;)\s*", _gh_norm):
        _gh_p = re.sub(r"^\s*sudo\s+", "", _gh_piece).strip()
        try:
            _gh_parts = shlex.split(_gh_p)
        except ValueError:
            continue
        if _gh_parts and _gh_parts[0] == "gh":
            return None

    # `git branch` (incl. rename `git branch -m master main`, `-M`, `-a`, `-v`)
    # is a LOCAL operation that does NOT need push credentials and, critically,
    # the git-op translator mangles it (it reads `parts[2]` as the branch name,
    # so `git branch -m master main` becomes action 'branch' path '-m' and the
    # real `command` is dropped; see mission 7). Run the WHOLE pipeline natively
    # in the shell so the branch rename (and any sibling git steps) execute as
    # written against the injected-token environment.
    _branch_norm = re.sub(r"^\s*sudo\s+", "", cmd).strip()
    for _br_piece in re.split(r"\s*(?:\|\||&&|;)\s*", _branch_norm):
        _br_p = re.sub(r"^\s*sudo\s+", "", _br_piece).strip()
        try:
            _br_parts = shlex.split(_br_p)
        except ValueError:
            continue
        if _br_parts and _br_parts[0] == "git" and len(_br_parts) > 1 and _br_parts[1] == "branch":
            return None

    # Split compound commands; trailing `|| true` / `&& true` guards are dropped.
    pieces = re.split(r"\s*(?:\|\||&&|;)\s*", cmd.strip())
    routed: list[dict] = []

    for raw in pieces:
        piece = re.sub(r"^\s*sudo\s+", "", raw).strip()
        # Drop shell redirections (e.g. `2>&1`, `>/dev/null`) that would confuse
        # the git CLI if passed through as positional arguments.
        piece = re.sub(r"\s*2>&1|\s*2>/dev/null|\s*&>[\s\S]*|\s*>/dev/null", "", piece).strip()
        if not piece:
            continue
        try:
            parts = shlex.split(piece)
        except ValueError:
            return None
        if not parts:
            continue
        bin_name = parts[0]
        sub = parts[1] if len(parts) > 1 else ""

        if bin_name == "git":
            r = _translate_git_parts(parts, sub)
            if r is not None:
                routed.append(r)
            # Unknown git subcommands (e.g. `git remote -v`, `git branch -a`)
            # are SKIPPED rather than aborting the whole pipeline, so a
            # sibling `git push` is still intercepted and routed through the
            # credentialed git tool. The skipped command's output is simply
            # not produced (the model can re-issue it as a standalone call).
            continue
        elif bin_name == "gh":
            # NOTE: `gh` is handled NATIVELY above (the whole pipeline is run as
            # a shell command when any `gh` is present, since the sandbox has the
            # `gh` CLI + injected GITHUB_TOKEN). This branch is only reachable if
            # a pipeline somehow contained `gh` without tripping the early
            # return; treated as a no-op so it cannot break the git pipeline.
            r = _translate_gh_parts(parts, sub)
            if r is not None:
                routed.append(r)
            continue
        elif bin_name in _SHELL_NOISE_CMDS:
            # Non-git noise (echo, ls, true, cat, ...) are safe to skip; irrelevant
            # to the git pipeline.
            continue
        else:
            # A real, non-git command mixed into the pipeline: we cannot run it
            # through the git tool, so don't intercept at all.
            return None

    return routed or None


# Git subcommands the execution git handler understands. Used to alias bare
# subcommand tool names (e.g. "branch") AND to recognize a git-op-shaped
# WorkspaceShellRequest payload so it can be re-routed through the
# credentialed git tool instead of failing at the raw shell (which has no git
# credentials and requires a `command` string).
_GIT_OP_SUBCOMMANDS = {
    "status", "st", "add", "commit", "ci", "push", "pull", "fetch", "log",
    "branch", "checkout", "co", "show", "init", "merge", "rebase", "stash",
    "reset", "clean", "tag", "clone", "switch", "restore", "mv", "rm",
    "remote", "diff",
}


def _is_git_op_shell_payload(payload) -> dict | None:
    """Detect a ``workspaceshellrequest`` whose payload is actually a mis-emitted
    git operation (e.g. ``{"action": "branch", "path": "-M"}`` with no ``command``).

    Such calls would otherwise be POSTed to the raw shell, which has no git
    credentials and lacks a ``command`` key, so the step fails. Re-routing them
    through the credentialed ``gitoperationrequest`` tool (which understands the
    ``action``/``path``/``commit_message`` shape) makes them authenticate + succeed.

    Returns a normalized git-op dict, or ``None`` when the payload is a real shell
    command / a legitimate WorkspaceShellRequest / not git-shaped.
    """
    if not isinstance(payload, dict):
        return None
    if payload.get("command") or payload.get("commands"):
        return None
    if str(payload.get("@type") or "").lower() == "workspaceshellrequest":
        return None
    act = str(payload.get("action") or "").strip().lower()
    if act in _GIT_OP_SUBCOMMANDS:
        _norm = dict(payload)
        _norm["action"] = act
        return _norm
    return None


def _route_workspace_shell_to_git(lookup_action: str, payload):
    """Apply the workspace-shell -> git interception.

    Returns ``(lookup_action, payload, git_batch)``.

    - A raw shell ``git``/``gh`` command is translated into one or more
      credentialed ``gitoperationrequest`` ops (``git_batch`` carries the
      extra ops to fan out after the first POST).
    - A git-op-shaped payload mis-emitted as a shell call (e.g.
      ``{"action": "branch", "path": "-M"}`` with no ``command``) is also
      re-routed to the credentialed git tool so it authenticates + succeeds.
    """
    if lookup_action != "workspaceshellrequest" or not isinstance(payload, dict):
        return lookup_action, payload, None
    _shell_cmd = payload.get("command") or ""
    _routed = _translate_shell_to_git_op(_shell_cmd)
    if _routed:  # non-empty list of git-op payloads
        return "gitoperationrequest", _routed[0], _routed
    _git_op = _is_git_op_shell_payload(payload)
    if _git_op:
        return "gitoperationrequest", _git_op, None
    return lookup_action, payload, None


def _translate_git_parts(parts: list[str], sub: str) -> dict | None:
    """Translate a single parsed ``git <sub> ...`` command into a git-op payload."""
    if sub in ("status", "st", ""):
        return {"action": "status"}
    if sub == "diff":
        path = parts[2] if len(parts) > 2 else "."
        return {"action": "diff", "path": path}
    if sub in ("add",):
        path = " ".join(parts[2:]) if len(parts) > 2 else "."
        return {"action": "add", "path": path}
    if sub in ("commit", "ci"):
        msg = _git_commit_message_from_parts(parts)
        return {"action": "commit", "commit_message": msg or "chore: update"}
    if sub == "push":
        return {"action": "push", "branch": _git_branch_from_parts(parts, "push")}
    if sub == "pull":
        return {"action": "pull", "branch": _git_branch_from_parts(parts, "pull")}
    if sub == "fetch":
        return {"action": "fetch"}
    if sub == "log":
        return {"action": "log", "log_count": _git_log_count(parts)}
    if sub in ("branch",):
        name = parts[2] if len(parts) > 2 else "."
        return {"action": "branch", "path": name}
    if sub in ("checkout", "co"):
        if len(parts) < 3:
            return None
        return {"action": "checkout", "path": parts[2]}
    if sub == "show":
        path = parts[2] if len(parts) > 2 else "."
        return {"action": "show", "path": path}
    if sub == "init":
        return {"action": "init"}
    if sub == "remote" and len(parts) > 2 and parts[2] == "add":
        if len(parts) >= 5:
            return {"action": "remote_add", "remote_name": parts[3], "repo_url": parts[4]}
        return None
    if sub == "remote":
        # `git remote -v` / `git remote get-url origin` etc. -> show remotes.
        return {"action": "remote"}
    # Unknown git subcommand: return None so the caller SKIPS it (rather than
    # aborting the whole pipeline); a sibling `git push` is still intercepted.
    return None


def _translate_gh_repo_create(parts: list[str]) -> dict | None:
    """Translate ``gh repo create <name> [flags]`` into a repo_create payload."""
    repo_name = _gh_repo_create_name(parts)
    if not repo_name:
        return None
    private = "--private" in parts and "--public" not in parts
    description = _gh_flag_value(parts, "--description", "-d")
    return {
        "action": "repo_create",
        "repo_name": repo_name,
        "private": private,
        "description": description,
    }


def _translate_gh_parts(parts: list[str], sub: str) -> dict | None:
    """Translate a single parsed ``gh <sub> ...`` command into a git-op payload.

    The sandbox has no ``gh`` CLI, so every ``gh`` command the model issues
    there would fail. We honor the credentialed-safe subset and turn the rest
    into informational no-ops:

      - ``gh repo create <name>``  -> repo_create (existing behavior)
      - ``gh repo clone <url>``    -> repo_clone (the workspace is ALREADY a
            git repo bound to its GitHub remote, so cloning is redundant; the
            git handler reports the existing origin instead of failing)
      - any other ``gh ...``        -> gh_noop (informational no-op that tells
            the model to use GitOperationRequest / WorkspaceFileWriteRequest)
    """
    if sub == "repo" and len(parts) > 2 and parts[2] == "create":
        return _translate_gh_repo_create(parts)
    if sub == "repo" and len(parts) > 2 and parts[2] == "clone":
        # First positional arg after `clone` is the clone target (url or owner/repo).
        target = ""
        for tok in parts[3:]:
            if tok.startswith("-"):
                continue
            target = tok
            break
        return {"action": "repo_clone", "repo_url": target}
    # `gh repo view`, `gh auth status`, `gh pr`, `gh api`, ...: no-op.
    return {"action": "gh_noop", "gh_command": " ".join(parts[1:])}


def _git_commit_message_from_parts(parts: list[str]) -> str | None:
    """Extract the message from ``git commit -m "msg"`` / ``--message "msg"``."""
    for i, tok in enumerate(parts):
        if tok in ("-m", "--message", "-F", "--file") and i + 1 < len(parts):
            return parts[i + 1]
    # Bare ``git commit <msg>`` (single token, no -m): treat remainder as message.
    if len(parts) > 2:
        return " ".join(parts[2:])
    return None


def _git_branch_from_parts(parts: list[str], verb: str) -> str:
    """Extract the branch from ``git push/pull [options] [remote] [branch]``."""
    # Drop leading options (-u, --set-upstream, --force, -f, --tags, etc.)
    rest = [p for p in parts[2:] if not p.startswith("-")]
    # Pattern: remote branch  OR  remote local:remote  OR  branch
    if len(rest) >= 2:
        # git push origin main  -> branch is last token (or right side of refspec)
        last = rest[-1]
        if ":" in last:
            last = last.split(":")[-1]
        return last
    if len(rest) == 1:
        return rest[0]
    return "microservices"


def _git_log_count(parts: list[str]) -> int:
    for tok in parts:
        m = re.match(r"-(\d+)$", tok)
        if m:
            return int(m.group(1))
        m = re.match(r"--max-count=(\d+)$", tok)
        if m:
            return int(m.group(1))
    return 10


def _gh_repo_create_name(parts: list[str]) -> str | None:
    """Extract the repo name from ``gh repo create <name> [flags]``."""
    value_flags = {"--source", "-s", "--description", "-d", "--homepage", "-h",
                   "--team", "-t", "--template", "--license", "-l", "--gitignore"}
    i = 3  # skip ["repo", "create"]
    while i < len(parts):
        a = parts[i]
        if a.startswith("-"):
            if a in value_flags and i + 1 < len(parts):
                i += 2
                continue
            i += 1
            continue
        return a
    return None


def _gh_flag_value(parts: list[str], *flags: str) -> str | None:
    for i, tok in enumerate(parts):
        if tok in flags and i + 1 < len(parts):
            return parts[i + 1]
    return None


# How many identical-result shell runs in a row count as a stuck loop.
NO_PROGRESS_WINDOW = 4




def normalize_shell_goal(command: str) -> str:
    """Collapse the volatile parts of a shell command so that

        SDL_VIDEODRIVER=dummy python main.py --selftest 2>&1
    and
        SDL_VIDEODRIVER=dummy python main.py --selftest 2>/tmp/e; echo EXIT=$?; cat /tmp/e | tail -30

    map to the SAME goal key. We only care about the executable + script + args
    that decide *what* runs, not redirections or exit-code/inspection wrappers;
    otherwise a re-run with a slightly different wrapper evades loop detection.
    """
    if not command:
        return ""
    s = command
    # 1) Drop inspection/exit-code probes FIRST, before env-strip, because
    #    `echo EXIT=$?` would otherwise look like an env assignment to step 3
    #    and survive. These wrappers must not change the normalized goal.
    s = re.sub(r';\s*echo\s+EXIT=.*$', '', s)
    s = re.sub(r';\s*cat\s+\S+(?:\s*\|\s*tail\s*-\d+)?', '', s)
    # 2) Drop redirections (stdout/stderr).
    s = re.sub(r'2>&1|2>/dev/null|&>\s*/?\S*|2>\s*/?\S+|>\s*/?\S+', ' ', s)
    # 3) Drop leading env-var assignments: FOO=bar BAZ=1
    s = re.sub(r'(?:\s|^)[A-Z][A-Z0-9_]*=[^\s"\']+', ' ', s)
    # 4) Collapse whitespace and lowercase.
    s = re.sub(r'\s+', ' ', s).strip().lower()
    return s[:160]


def outcome_digest(exec_data) -> str:
    """Short, stable fingerprint of a tool result so we can tell whether a
    re-run produced *identical* output (no progress) vs a new error.

    For a shell run this is the tail of the combined stdout/stderr: the part
    that usually holds the actual error (e.g. a NameError traceback). An empty
    digest means the command produced no meaningful output (a clean pass).
    """
    if not isinstance(exec_data, dict):
        return "na"
    msg = exec_data.get("message") or exec_data.get("detail") or ""
    msg = re.sub(r'\s+', ' ', str(msg)).strip()
    return msg[-200:]


def detect_no_progress(outcomes: list[tuple[str, str]], window: int = NO_PROGRESS_WINDOW) -> bool:
    """True when the last ``window`` shell runs share ONE goal AND produced
    IDENTICAL (non-empty) output. Catches the "exit-0 but never makes progress"
    loop that ``detect_repetitive_failure`` (which needs all-fail) misses, e.g.
    a ``--selftest`` that crashes before printing GAME_OK yet still returns a
    successful shell exit, so the agent re-runs it forever. The non-empty
    requirement avoids flagging clean, repeated passes (empty output).
    """
    if len(outcomes) < window:
        return False
    last = outcomes[-window:]
    if any(not out for _, out in last):
        return False
    goals = {g for g, _ in last}
    outs = {o for _, o in last}
    return len(goals) == 1 and len(outs) == 1


def no_progress_directive(stage: int, iter_num: int, goal: str, out: str) -> str:
    """Build the escalating loop-control directive for a detected no-progress loop.

    Three stages (never a blind abort):
      stage 1 PROBE:    stop re-running; read the error + source; make a DISTINCT fix.
      stage 2 REDIRECT: steer to a different debug route (web search, recall its
                          own history, re-read source) instead of another blind attempt.
    stage 3 is a hard abort handled separately by the caller.
    """
    goal_s = goal[:90]
    out_s = out[:60]
    if stage == 1:
        return (
            f"ITERATION {iter_num}: LOOP PROBE: you have run the same command "
            f"({goal_s!r}) repeatedly and the output has not changed "
            f"(fingerprint: {out_s!r}). Re-running it will NOT help. "
            f"STOP and diagnose: use RavenRecallRequest (only='shell' or only='failed') "
            f"to inspect prior runs, READ the source file involved and the captured "
            f"error above, identify the root cause, and make a DISTINCT fix, not "
            f"another identical run."
        )
    if stage == 2:
        return (
            f"ITERATION {iter_num}: LOOP REDIRECT: still looping on {goal_s!r} "
            f"with identical output ({out_s!r}). Another identical attempt will "
            f"fail the same way. Take a DIFFERENT route to diagnose:\n"
            f"  1. websearchrequest: search the web for the exact error / how the "
            f"library or API actually works (e.g. the F821 undefined name, the missing "
            f"import, or the correct raylib/pygame call). External docs beat guessing.\n"
            f"  2. RavenRecallRequest (only='failed'): review what you already tried and "
            f"what the prior errors were so you don't repeat them.\n"
            f"  3. WorkspaceFileReadRequest: re-read the actual source file (not just "
            f"patch from memory) and the captured error above, then make a DISTINCT fix.\n"
            f"Do NOT run {goal_s!r} again until you have changed the underlying code "
            f"based on what you learned from the web/history."
        )
    return ""


_VERIFY_COMMAND_HINTS = (
    "test", "lint", "pytest", "ruff", "mypy", "eslint", "prettier",
    "npm test", "npm run", "go test", "cargo test", "tox", "flake8", "tsc",
)


def is_verification_action(action_name: str, payload: dict | None) -> bool:
    """True when an action constitutes verification (lint/test) of produced code.

    Language-agnostic: covers the WorkspaceLint tool and any shell command that
    runs a project's linter/test runner (ruff, pytest, eslint, npm test, ...).
    """
    action_name = (action_name or "").lower()
    if action_name == "workspacelintrequest":
        return True
    if action_name == "workspaceshellrequest" and isinstance(payload, dict):
        cmd = str(payload.get("command") or payload.get("commands") or "").lower()
        return any(hint in cmd for hint in _VERIFY_COMMAND_HINTS)
    return False


_NON_CODE_DOC_EXTS = frozenset({"md", "txt", "rst", "csv", "log"})
_DOC_INSPECT_CMDS = ("cat", "head", "tail", "wc", "grep", "ls", "stat", "test")


def non_code_verified_files(
    action_name: str,
    payload: dict | None,
    written_files: set[str],
    cited_reports: set[str] | None = None,
) -> set[str]:
    """Return the subset of *written_files* that were verified by a non-code
    doc inspection action (read/inspect of markdown, csv, log, etc.).

    A shell ``cat``/``grep`` of a report that cites sources proves only that the
    text exists, not that its citations are real; those reports must go through
    the citation gate instead.
    """
    action_name = (action_name or "").lower()
    result: set[str] = set()
    for fp in written_files:
        ext = fp.rsplit(".", 1)[-1].lower() if "." in fp else ""
        if ext not in _NON_CODE_DOC_EXTS:
            continue
        fp_lower = fp.lower()
        fp_base = os.path.basename(fp).lower()
        if action_name == "workspacefilereadrequest" and isinstance(payload, dict):
            checked = str(payload.get("file_path") or payload.get("path") or payload.get("relative_path") or "").lower()
            if checked in (fp_lower, fp_base):
                result.add(fp)
        elif action_name == "workspaceshellrequest" and isinstance(payload, dict):
            if cited_reports and fp in cited_reports:
                continue
            cmd_parts = str(payload.get("command") or payload.get("commands") or "").lower()
            words = cmd_parts.split()
            if not any(word in _DOC_INSPECT_CMDS for word in words):
                continue
            if fp_lower in cmd_parts or os.path.basename(fp).lower() in cmd_parts:
                result.add(fp)
    return result


#: Report inspections allowed after citations verify before the mission auto-completes.
CITATION_FINISH_INSPECTION_LIMIT = 2


def report_nudge_finished(inspection_turns: int) -> bool:
    """True when enough post-verification report inspections have happened."""
    return int(inspection_turns or 0) >= CITATION_FINISH_INSPECTION_LIMIT


def is_report_inspection(
    lookup_action: str,
    payload: object,
    report_path: str | None,
) -> bool:
    """True when a read-only call only inspects the already-verified report."""
    if not report_path or not isinstance(payload, dict):
        return False
    report_lower = report_path.lower().replace("\\", "/")
    report_base = report_lower.rsplit("/", 1)[-1]
    if lookup_action == "workspacefilereadrequest":
        candidate = str(
            payload.get("file_path") or payload.get("path") or ""
        ).lower().replace("\\", "/")
        if not candidate:
            return False
        return candidate == report_lower or candidate.rsplit("/", 1)[-1] == report_base
    if lookup_action == "workspaceshellrequest":
        command = str(payload.get("command") or payload.get("commands") or "").lower()
        if not any(word in _DOC_INSPECT_CMDS for word in command.split()):
            return False
        return report_lower in command or report_base in command
    return False


def is_completion_echo_command(command: str) -> bool:
    """True when *command* is a bare echo/printf that only announces completion
    without doing any real work (no pipes, redirects, or side effects)."""
    cmd = command.strip().lower()
    if not (cmd.startswith("echo ") or cmd.startswith("printf ")):
        return False
    if any(op in cmd for op in (">", "|", "&&", "||", ";")):
        return False
    return any(ind in cmd for ind in COMPLETION_INDICATORS) or any(
        phrase in cmd for phrase in ("mission complete", "task complete", "all done")
    )


def pending_verification(written: set[str], verified: set[str]) -> list[str]:
    """Files that were written but never linted/tested before finishing."""
    return sorted(set(written) - set(verified))


def completion_hold_kind(
    answer: str,
    open_objectives: list[str] | None,
    unverified: list[str] | None,
    citation_problems: int = 0,
) -> str | None:
    """Why a completion phrase must NOT end the mission yet (``None`` = it may).

    The runtime decides completion, not the model's words: open objectives,
    unsupported citations, and written-but-unverified files all outrank
    ``COMPLETION_INDICATORS``.
    """
    if not any(ind in str(answer or "").lower() for ind in COMPLETION_INDICATORS):
        return None
    if open_objectives:
        return "objectives"
    if citation_problems:
        return "citations"
    if unverified:
        return "verification"
    return None

async def sd_proxy_base_url() -> str:
    """The desktop image (SD) proxy's base URL: the llm_local_url setting.

    The SD backend is only reachable through that proxy; the old fixed
    ALPACA_SD_URL (port 8081 direct) cannot be reached from the server, so
    every caller asks here. Raises RuntimeError when it is not configured.
    """
    settings = await get_dynamic_llm_settings()
    url = (settings.get("llm_local_url") or "").strip().rstrip("/")
    if not url:
        raise RuntimeError("llm_local_url not configured in Identity settings (Settings > AI & Compute).")
    return url


async def get_dynamic_llm_settings() -> dict:
    """Fetches elastic LLM routing configuration directly from the Identity DB."""
    try:
        async with shared_http_client() as client:
            resp = await client.get(
                f"{IDENTITY_SVC}/api/settings",
                headers={"X-Internal-Secret": INTERNAL_SECRET},
                timeout=aiohttp.ClientTimeout(total=3.0),
            )
            if resp.status == 200:
                fetched = {item["key"]: item["value"] for item in await resp.json()}
                for k, v in list(fetched.items()):
                    if not v:
                        fetched[k] = None
                return fetched
    except Exception as e:
        log.error(f"[AgentLoop] Failed to fetch dynamic LLM settings: {e}")
    return {}


async def _mission_provider_name(mission_id: int | None) -> str | None:
    """The explicit provider stored on a mission row, or None.

    None means the mission did not opt in, so it runs on the household's active
    provider. The row is the source of truth (not the job payload) so resumes,
    checkpoints and retries keep the provider the mission was created with.
    Best-effort: a lookup failure must not change routing or abort the mission.
    """
    if not mission_id:
        return None
    try:
        async with shared_http_client() as client:
            resp = await client.get(
                f"{IDENTITY_SVC}/api/raven/missions/{mission_id}",
                headers={"X-Internal-Secret": INTERNAL_SECRET},
                timeout=aiohttp.ClientTimeout(total=3.0),
            )
            if resp.status != 200:
                log.warning(f"[AgentLoop] Could not read provider for mission {mission_id}: HTTP {resp.status}")
                return None
            data = await resp.json()
    except Exception as e:
        log.warning(f"[AgentLoop] Could not read provider for mission {mission_id}: {e}")
        return None
    name = str((data or {}).get("provider") or "").strip().lower()
    return name or None

# The local server's live context per (url, model): (n_ctx, monotonic time).
# Only a reported value is kept, so a model that is not loaded yet is asked again.
_LIVE_CTX_TTL_S = 60.0
_live_ctx_cache: dict[tuple[str, str], tuple[int, float]] = {}


async def _live_local_ctx(local_url: str, model: str) -> tuple[int | None, str]:
    """Ask the local server (alpaca-proxy GET /admin/context) for the model's live context.

    Returns (n_ctx_per_slot, or n_ctx when per-slot is null; reason). The value is
    None when the endpoint is missing (older proxy, 404), the model is not loaded,
    or the call failed; the reason says which. The endpoint never loads a model.
    """
    key = (local_url.rstrip("/"), model)
    hit = _live_ctx_cache.get(key)
    if hit is not None and time.monotonic() - hit[1] < _LIVE_CTX_TTL_S:
        return hit[0], "cached"
    try:
        async with shared_http_client() as client:
            resp = await client.get(f"{key[0]}/admin/context", params={"model": model},
                                    timeout=aiohttp.ClientTimeout(total=3.0, sock_connect=2.5))
            if resp.status == 404:
                return None, "the server has no /admin/context (404)"
            if resp.status != 200:
                return None, f"/admin/context answered HTTP {resp.status}"
            data = json.loads((await resp.text()).strip() or "{}")
    except Exception as e:
        if local_ai.LLM.record_failure(e):
            return None, "unreachable"  # logged once by the breaker
        return None, f"/admin/context failed ({e!r})"
    per_slot, total = data.get("n_ctx_per_slot"), data.get("n_ctx")
    live = per_slot if per_slot is not None else total
    if not data.get("loaded") or live is None:
        return None, f"{model} is not loaded on the server yet"
    try:
        live = int(live)
    except (TypeError, ValueError):
        return None, f"/admin/context reported a bad n_ctx ({live!r})"
    if live <= 0:
        return None, f"/admin/context reported a bad n_ctx ({live!r})"
    _live_ctx_cache[key] = (live, time.monotonic())
    return live, "n_ctx_per_slot" if per_slot is not None else "n_ctx"


async def get_vram_safe_params(model: str, settings: dict, provider_name: str | None = None) -> dict:
    """Dynamically checks VRAM pressure using DB constraints.

    ``provider_name`` is the provider THIS mission runs on. Cloud providers have
    no local VRAM to probe (and no ``/api/ps`` or ``/admin/context``), so they
    take their context window from ``llm_cloud_max_ctx_<provider>`` instead of
    the local live-context/VRAM logic.
    """
    # num_predict is carved OUT of num_ctx by Ollama, so an oversized output
    # reservation starves the INPUT budget. 8192 left only ~3k tokens for the
    # code+history after the ~5k-token system prompt, so the model could not
    # see a test file and its implementation together to fix import mismatches.
    # 4096 still fits a full file write and doubles the input budget for free
    # (no VRAM cost: num_predict does not change resident VRAM).
    # num_predict=4096 + 65536 ctx: a 4096-token gen took 180-270s, so only
    # ~17 iters fit the 1920s mission cap -> timeout before converging. 2048
    # halved per-infer time (~90-135s) but OBSERVED LIVE: 2048 is too small to
    # finish writing a real module in ONE generation, so the model truncated
    # mid-file, fell back to prose garbage (rejected by the malformed-call
    # gate), and looped until the wall-clock cap. 3072 is the measured
    # compromise: large enough that cli.py/tests/core.py complete in one turn
    # (no truncation -> no prose fallback), but per-infer stays ~120-180s so
    # ~10-12 iters fit the cap, enough to write the lib, test, and push.
    params = {
        "num_predict": 3072,
        "temperature": 0.1,
        "top_p": 0.9,
        "repeat_penalty": 1.1,
        "thinking": False,  # Disable thinking blocks to get content faster
    }

    if provider_name and provider_name != "ollama":
        max_ctx = cloud_max_ctx(settings, provider_name)
        params["num_ctx"] = max_ctx
        log.info(f"[AgentLoop] {model}: cloud provider {provider_name} -> num_ctx={max_ctx}")
        return params

    local_url = settings.get("llm_local_url", "")
    # llm_local_max_ctx is an optional CAP on the server's live context; when the
    # live context is unknown it is the context, else 16384.
    cap_setting = str(settings.get("llm_local_max_ctx") or "").strip()
    cap = int(cap_setting) if cap_setting else None
    max_ctx = cap if cap is not None else 16384
    # P1: ALWAYS honor a known context (live, capped, or configured) as the baseline. The previous
    # behaviour only set num_ctx inside the successful /api/ps branch, so any
    # transient failure to reach Ollama silently fell back to Ollama's tiny
    # default context (context starvation -> 40-60 iterations). Now num_ctx is
    # set up front and only scaled DOWN when VRAM pressure is confirmed.
    params["num_ctx"] = max_ctx
    if not local_url:
        log.warning("[AgentLoop] llm_local_url not configured; returning default VRAM-safe params")
        # No local URL => not an Ollama/local model; drop the context hint so we
        # don't misconfigure a cloud provider.
        params.pop("num_ctx", None)
        return params

    if local_ai.LLM.is_down():
        # The breaker already knows the machine is off: no 3-second timeout (and
        # no warning) on every request just to learn it again.
        return params
    live_ctx, why = await _live_local_ctx(local_url, model)
    if live_ctx is not None:
        max_ctx = min(live_ctx, cap) if cap is not None else live_ctx
        params["num_ctx"] = max_ctx
        log.info(f"[AgentLoop] {model}: live context {live_ctx} ({why}), cap {cap if cap is not None else 'none'}"
                 f" -> num_ctx={max_ctx}")
    elif local_ai.LLM.is_down():
        return params  # the /admin/context call just opened the breaker; it logged once
    else:
        log.warning(f"[AgentLoop] {model}: live context unknown ({why}); using "
                    f"{'llm_local_max_ctx' if cap is not None else 'the default'} num_ctx={max_ctx}")
    try:
        async with shared_http_client() as client:
            resp = await client.get(f"{local_url.rstrip('/')}/api/ps",
                                    timeout=aiohttp.ClientTimeout(total=3.0, sock_connect=2.5))
            if resp.status == 200:
                raw_text = (await resp.text()).strip()
                if not raw_text:
                    return params

                try:
                    data = json.loads(raw_text)
                    models = data.get("models", [])
                    if len(models) > 1:
                        # 35B models need at least 4k context to handle complex system prompts + tool history
                        safe_ctx = max(4096, max_ctx // 2)
                        params["num_ctx"] = safe_ctx
                        log.info(f"[AgentLoop] VRAM PRESSURE. Scaling context down to {safe_ctx}.")
                    # else: keep the max_ctx baseline
                except json.JSONDecodeError:
                    log.warning(f"[AgentLoop] Failed to parse VRAM status (api/ps) from {local_url}; using num_ctx={max_ctx}")
    except Exception as e:
        # Never let a transient VRAM check drop the context to Ollama's default.
        if local_ai.LLM.record_failure(e):
            return params  # logged once by the breaker, not on every request
        log.warning(f"[AgentLoop] VRAM status check failed ({e!r}); using num_ctx={max_ctx}")
    return params


async def execute_inference(provider: BaseLLMProvider, model: str, messages: list, options: dict, chunk_callback: Callable[[str], Awaitable[None]] | None = None) -> dict:
    """Delegates inference to the specified provider.

    A local provider goes through the local AI's breaker (local_ai.py): while the
    machine is known to be off this raises ``BackendUnavailable`` at once, and a
    call that cannot connect opens the breaker and raises the same.
    """
    guarded = isinstance(provider, OllamaProvider)
    if guarded:
        local_ai.LLM.check()
    try:
        content = await provider.generate(model, messages, options=options, chunk_callback=chunk_callback)
    except Exception as e:
        if guarded and not isinstance(e, BackendUnavailable) and local_ai.LLM.record_failure(e):
            raise local_ai.LLM.unavailable() from e
        raise
    if guarded:
        local_ai.LLM.record_success()
    done_reason = (
        getattr(provider, "last_done_reason", None)
        or getattr(provider, "last_finish_reason", None)
    )
    return {
        "message": {"role": "assistant", "content": content},
        "done_reason": done_reason,
    }


async def execute_inference_with_kill(
    provider: BaseLLMProvider,
    model: str,
    messages: list,
    options: dict,
    mission_id: int | None,
    chunk_callback: Callable[[str], Awaitable[None]] | None = None,
) -> dict:
    """Run ``execute_inference`` but abort the instant a kill flag is set.

    The base provider only checks the kill flag *between* iterations, so a
    long-running (or wedged) LLM stream can block a cancel indefinitely.
    Here the stream runs as a task while a watcher polls the Redis kill key
    every couple of seconds and cancels the task the moment it is set, so a
    ``cancel`` takes effect during generation instead of at the next loop.
    """
    if not mission_id:
        return await execute_inference(provider, model, messages, options, chunk_callback=chunk_callback)

    from services.gateway.messaging import PRIORITY_LOW

    mission_options = dict(options or {})
    mission_options.setdefault("priority", PRIORITY_LOW)
    mission_options.setdefault("request_source", "shared-llm/raven")

    inf_task = asyncio.create_task(
        execute_inference(provider, model, messages, mission_options, chunk_callback=chunk_callback)
    )

    async def _kill_watch() -> None:
        while not inf_task.done():
            try:
                if await _is_kill_flag_set(mission_id):
                    log.warning(f"[AgentLoop] KILL flag detected for mission {mission_id} during inference; cancelling stream.")
                    inf_task.cancel()
                    return
            except Exception:
                pass
            await asyncio.sleep(2.0)

    watch = asyncio.create_task(_kill_watch())
    try:
        return await inf_task
    except asyncio.CancelledError:
        # Cancelled by the watcher -> confirm the flag and abort the mission.
        try:
            flagged = await _is_kill_flag_set(mission_id)
        except Exception:
            flagged = True
        if flagged:
            raise MissionKilledError(f"Mission {mission_id} killed during inference") from None
        raise
    finally:
        watch.cancel()
        # NOTE: CancelledError is a BaseException (not Exception) in Python 3.8+,
        # so `suppress(Exception)` would NOT swallow the cancellation raised by
        # awaiting the just-cancelled watcher, leaking it as a spurious
        # "user abort". Suppress CancelledError explicitly.
        with contextlib.suppress(asyncio.CancelledError):
            await watch

async def _save_b64_artifact(workspace_id: str, relative_path: str, content_base64: str, user_context: dict) -> tuple[int, dict]:
    """Persist a base64 blob (audio/image) into a workspace via files/write.

    Returns (http_status, parsed_json). Non-system workspaces REJECT writes
    without user_context (400 'User context is required'), which silently
    killed media saves until the interceptor began forwarding it.
    """
    async with shared_http_client() as _sc:
        _resp = await _sc.post(
            f"{WORKSPACE_RUNTIME_SVC}/files/write",
            json={
                "workspace_id": workspace_id,
                "relative_path": relative_path,
                "content_base64": content_base64,
                "create_parents": True,
                "user_context": user_context,
            },
            headers={"X-Internal-Secret": INTERNAL_SECRET},
            timeout=aiohttp.ClientTimeout(total=30.0),
        )
        if _resp.status == 200:
            try:
                return _resp.status, await _resp.json()
            except Exception:
                return _resp.status, {}
        return _resp.status, {"status": "ERROR", "detail": (await _resp.text())[:300]}



_stream_redis = None
_redis_cmd: "redis.Redis | None" = None  # shared command connection (GET/SET only; never used for pub/sub)

async def _drain_mission_steer(mission_id: int) -> list[dict]:
    """Drain queued steer entries for a mission (best-effort; never raises)."""
    entries: list[dict] = []
    if not mission_id:
        return entries
    global _stream_redis
    try:
        if not _stream_redis:
            _stream_redis = redis.from_url(REDIS_URL, decode_responses=True)
        key = f"raven:mission:steer:{mission_id}"
        while True:
            try:
                raw = await _stream_redis.lpop(key)
            except Exception:
                break
            if raw is None:
                break
            try:
                entry = json.loads(raw)
                if not isinstance(entry, dict):
                    entry = {"user": "unknown", "message": str(raw)}
            except Exception:
                entry = {"user": "unknown", "message": str(raw)}
            entries.append(entry)
    except Exception as e:
        import logging as _l
        _l.getLogger(__name__).warning(f"[AgentLoop] Failed to drain steer queue for mission {mission_id}: {e}")
    return entries


def _format_user_guidance(entries: list[dict]) -> str:
    lines = [f"Guidance from {e.get('user', 'unknown')}: {e.get('message', '')}" for e in entries]
    body = "\n".join(lines)
    return (
        "HIGH PRIORITY USER GUIDANCE (takes precedence over the current plan):\n"
        + body
        + "\nAdjust your plan to follow this guidance."
    )



async def _get_redis_cmd() -> "redis.Redis":
    """Return a shared Redis connection for non-pub/sub commands.

    Reusing one connection avoids the per-iteration ``redis.from_url()`` churn
    that the old kill/pause poll introduced.
    """
    global _redis_cmd
    if _redis_cmd is None:
        _redis_cmd = redis.from_url(REDIS_URL, decode_responses=True)
    return _redis_cmd


# Sentinel values that the control plane may write to a kill/pause flag to mean
# "not active". Because Redis returns these as non-empty strings
# (``decode_responses=True``), a naive ``if flag:`` would treat "false"/"0" as
# truthy and abort the mission. Always route flag reads through this helper.
_KILL_INACTIVE_VALUES = {"0", "false", "none", "null", "off", "no", ""}


async def _redis_flag_active(key: str) -> bool:
    """Return True only if a Redis flag key holds an active (non-sentinel) value.

    Safe against the classic Python-Redis string-eval bug: a flag holding
    "false" or "0" is treated as NOT active.
    """
    val = await (await _get_redis_cmd()).get(key)
    if not val:
        return False
    return str(val).strip().lower() not in _KILL_INACTIVE_VALUES


async def _is_kill_flag_set(mission_id: int) -> bool:
    """Return True only if the kill flag is explicitly set to an active value."""
    return await _redis_flag_active(f"raven:mission:kill:{mission_id}")


def mission_preempted_key(mission_id) -> str:
    """The Redis key holding the seconds a mission has spent preempted."""
    return f"raven:mission:preempted_s:{mission_id}"


async def _publish_preempted_seconds(mission_id, seconds: float) -> None:
    """Publish how many seconds this mission has spent preempted.

    The worker enforces the mission's hard deadline by wall clock, so the
    preempted seconds have to be visible outside the loop: time the mission
    spent waiting for the household is not time it spent working. The worker
    adds these seconds to the time it allows the mission, so a mission
    preempted for longer than its remaining time still finishes.
    """
    if not mission_id:
        return
    try:
        r = await _get_redis_cmd()
        await r.set(mission_preempted_key(mission_id), f"{max(0.0, float(seconds)):.3f}")
    except Exception as e:
        log.warning(f"[AgentLoop] Could not publish the preempted seconds of mission {mission_id}: {e}")


#: How often a paused mission re-checks its pause and kill keys.
PAUSE_POLL_SECONDS = 5.0


async def _mission_pause_requested(mission_id: int, pause_key: str) -> bool:
    """Whether the mission should hold at this checkpoint.

    Two signals, either one pauses: the in-process event the worker registered
    for this mission (set by a high-priority job, see
    ``InferenceJobQueue.request_preemption``), and the Redis pause flag (a
    user's pause from the API, or a preemption from this or another process).
    The event still works when Redis does not answer.
    """
    from services.gateway.messaging import mission_pause_event

    event = mission_pause_event(mission_id)
    if event is not None and event.is_set():
        return True
    try:
        return await _redis_flag_active(pause_key)
    except Exception as e:
        log.warning(f"[AgentLoop] Could not read the pause flag of mission {mission_id}: {e}")
        return False


async def _await_mission_resume(
    mission_id: int,
    stream_event: Callable[[str, str], Awaitable[Any]],
    preempted_base: float = 0.0,
) -> bool:
    """Block until a mission is resumed (or killed).

    Returns ``True`` if a KILL arrived while paused (caller should terminate),
    ``False`` once the mission is resumed (or was never actually paused).

    Uses subscribe-then-recheck to avoid a lost-wakeup race: the pause signals
    are re-read *after* subscribing, so a RESUME published before subscribe is
    observed, and any signal published after subscribe is delivered.

    ``stream_event`` is passed in (it is a closure nested inside AgentLoop).
    ``preempted_base`` is the time the mission was preempted before this
    pause; the seconds spent waiting here are published while the mission
    waits, so the worker's deadline does not count them.
    """
    from services.gateway.messaging import mission_pause_event

    pause_key = f"raven:mission:pause:{mission_id}"
    kill_key = f"raven:mission:kill:{mission_id}"
    if not await _mission_pause_requested(mission_id, pause_key):
        return False

    r_ps = None
    pubsub = None
    try:
        try:
            r_ps = redis.from_url(REDIS_URL, decode_responses=True)
            pubsub = r_ps.pubsub()
            await pubsub.subscribe(pause_key, kill_key)
        except Exception as e:
            # A preemption from this process pauses through its event alone,
            # so a Redis outage must not turn into "never paused".
            log.warning(f"[AgentLoop] No pub/sub for mission {mission_id}; polling instead: {e}")
            pubsub = None
        # Re-check after subscribe to avoid lost-wakeup race
        if not await _mission_pause_requested(mission_id, pause_key):
            return False
        log.warning(f"[AgentLoop] MISSION PAUSED for {mission_id}. Waiting for resume signal.")
        await stream_event("system", "Mission paused, waiting for LLM access to become available.")
        loop = asyncio.get_running_loop()
        paused_at = loop.time()
        # Poll rather than listen forever: the pause key expires (an hour) with
        # nothing published, and listen() then never returned, holding the one
        # worker every chat reply waits on. A missing key counts as resumed.
        while True:
            message = None
            if pubsub is not None:
                with contextlib.suppress(Exception):
                    message = await pubsub.get_message(ignore_subscribe_messages=True, timeout=PAUSE_POLL_SECONDS)
            else:
                await asyncio.sleep(PAUSE_POLL_SECONDS)
            killed = False
            if message and (message.get("channel") == kill_key or message.get("data") == "KILL"):
                killed = True
            elif message and message.get("data") == "RESUMED":
                # A resume lifts the flag; only a preemption still running in
                # this process (its event) keeps the mission waiting.
                event = mission_pause_event(mission_id)
                if event is None or not event.is_set():
                    break
            else:
                with contextlib.suppress(Exception):
                    killed = await _redis_flag_active(kill_key)
                if not killed and not await _mission_pause_requested(mission_id, pause_key):
                    break
            if killed:
                log.warning(f"[AgentLoop] MISSION KILL SIGNAL RECEIVED while paused for {mission_id}. Terminating.")
                await stream_event("system", "Mission terminated by user.")
                return True
            # The wait is time the mission did not work: publish it so the
            # worker's deadline keeps counting the work, not the wait.
            await _publish_preempted_seconds(mission_id, preempted_base + (loop.time() - paused_at))
        log.info(f"[AgentLoop] Mission {mission_id} resumed.")
        await stream_event("system", "Mission resumed.")
        return False
    finally:
        if pubsub is not None:
            with contextlib.suppress(Exception):
                await pubsub.unsubscribe(pause_key, kill_key)
            with contextlib.suppress(Exception):
                await pubsub.close()
        if r_ps is not None:
            with contextlib.suppress(Exception):
                await r_ps.close()


async def _wait_for_preemption_clear(
    mission_id: int,
    stream_event: Callable[[str, str], Awaitable[Any]],
    cap_seconds: float,
    preempted_base: float = 0.0,
) -> tuple[bool, float]:
    """Wait for a preemption to lift, backing off from 5 s up to 60 s.

    Returns ``(cleared, waited_seconds)``. ``cleared`` is True once the
    preemption ended; False when the mission stayed preempted for longer than
    ``cap_seconds`` (continuous preemption) and the caller should pause it
    cleanly instead of failing it. Kill signals are honoured while waiting.

    The seconds spent waiting are published while the mission waits, so the
    worker does not count the preemption against the mission's deadline.
    """
    from services.gateway.messaging import PREEMPTED, mission_pause_event

    pause_key = f"raven:mission:pause:{mission_id}"
    loop = asyncio.get_running_loop()
    started = loop.time()
    delay = 5.0
    announced = False

    while True:
        waited = loop.time() - started
        if waited >= cap_seconds:
            return False, waited

        try:
            if await _is_kill_flag_set(mission_id):
                return False, waited
        except Exception as e:
            log.warning(f"[AgentLoop] Kill-flag check failed while waiting for preemption on mission {mission_id}: {e}")

        event = mission_pause_event(mission_id)
        event_set = event is not None and event.is_set()
        redis_preempted = False
        try:
            r_cmd = await _get_redis_cmd()
            val = await r_cmd.get(pause_key)
            redis_preempted = str(val or "").strip().upper() == PREEMPTED
        except Exception as e:
            log.warning(f"[AgentLoop] Pause-flag read failed while waiting for preemption on mission {mission_id}: {e}")

        if not event_set and not redis_preempted:
            if announced:
                log.info(f"[AgentLoop] Mission {mission_id} resumed after household preemption ({waited:.1f}s).")
                await stream_event("system", "Mission resumed.")
            return True, waited

        # The preemption is time the mission did not work: publish it so the
        # worker's deadline keeps counting the work, not the wait.
        await _publish_preempted_seconds(mission_id, preempted_base + waited)

        if not announced:
            log.info(f"[AgentLoop] Mission {mission_id} paused for a household request.")
            await stream_event("system", "Mission paused for a household request.")
            announced = True

        sleep_for = min(delay, 60.0, max(0.0, cap_seconds - waited))
        if sleep_for <= 0:
            return False, waited
        # Sleep in short chunks so kill/preemption-clear checks stay responsive.
        sleep_deadline = loop.time() + sleep_for
        while True:
            remaining = sleep_deadline - loop.time()
            if remaining <= 0:
                break
            await asyncio.sleep(min(2.0, remaining))
            try:
                if await _is_kill_flag_set(mission_id):
                    return False, loop.time() - started
            except Exception as e:
                log.warning(f"[AgentLoop] Kill-flag check failed while waiting for preemption on mission {mission_id}: {e}")
            event = mission_pause_event(mission_id)
            event_set = event is not None and event.is_set()
            redis_preempted = False
            try:
                r_cmd = await _get_redis_cmd()
                val = await r_cmd.get(pause_key)
                redis_preempted = str(val or "").strip().upper() == PREEMPTED
            except Exception as e:
                log.warning(f"[AgentLoop] Pause-flag read failed while waiting for preemption on mission {mission_id}: {e}")
            if not event_set and not redis_preempted:
                waited = loop.time() - started
                if announced:
                    log.info(f"[AgentLoop] Mission {mission_id} resumed after household preemption ({waited:.1f}s).")
                    await stream_event("system", "Mission resumed.")
                return True, waited
        delay = min(delay * 2, 60.0)


# Phrases that indicate the model believes the mission is genuinely done. When a
# no-tool text reply contains one of these AND the mission has already produced
# successful tool calls, the runtime terminates cleanly instead of nudging the
# (correctly-finished) agent to keep emitting tool calls for up to
# MAX_IDLE_NUDGES turns, which wastes iterations and confuses the model into a
# "complete -> re-prompt -> complete" loop.
COMPLETION_INDICATORS = [
    "mission complete",
    "mission is complete",
    "task complete",
    "task is complete",
    "i have completed",
    "the mission is done",
    "mission accomplished",
    "successfully created",
    "has been successfully created",
    "has been completed",
    "the task is complete",
]


#: How a mission's result starts when it was stopped before finishing its work:
#: a kill or cancel, the worker's time limit, every inference retry failing, or
#: a salvage report kept with required answers still missing. Such a result is
#: a failure however long it is.
MISSION_STOPPED_PREFIXES = (
    "mission terminated",
    "mission aborted",
    "mission stopped",
    "system error:",
    "error: partial report",
    # v20: the loop ended on a step/time cap and even the dedicated salvage
    # write could not create the required deliverable.
    "required deliverable",
)

#: A clean pause is resumable and must not be recorded as a failed mission.
MISSION_PAUSED_PREFIXES = (
    "mission paused:",
)

#: How a salvage-on-stop result starts when the report could not be fully cited.
CITATION_SALVAGE_PREFIX = "COMPLETED WITH UNVERIFIED CITATIONS:"

#: How long the end-of-run salvage write may take. The live local model (Bonsai
#: 27B) needs up to 234 s for 3072 tokens, so a 6144-token write cannot finish
#: inside the old 120 s cap. Override with ``RAVEN_SALVAGE_TIMEOUT_S``.
SALVAGE_WRITE_TIMEOUT_S = 600.0
SALVAGE_WRITE_TIMEOUT_ENV = "RAVEN_SALVAGE_TIMEOUT_S"


def salvage_write_timeout_s() -> float:
    """The salvage write timeout, with the env override read at call time.

    Invalid values (non-numeric, zero, negative, NaN/inf) fall back to
    ``SALVAGE_WRITE_TIMEOUT_S`` rather than disabling or inverting the cap.
    """
    raw = os.environ.get(SALVAGE_WRITE_TIMEOUT_ENV)
    if raw is not None and raw.strip():
        try:
            value = float(raw)
        except ValueError:
            value = 0.0
        if math.isfinite(value) and value > 0:
            return value
    return SALVAGE_WRITE_TIMEOUT_S


def cited_report_completion_text(report_path: str) -> str:
    """The result text when a verified report is the mission deliverable."""
    return (
        f"Mission complete: {report_path} was written and its citations verify "
        "against sources fetched during the mission."
    )


def _unanswered_required_items(problems: list) -> list[str]:
    """Required questions a salvage report never answered (``Not answered: ...``)."""
    unanswered: list[str] = []
    for problem in problems or []:
        if isinstance(problem, dict):
            kind = problem.get("kind")
            message = str(problem.get("message") or "")
        else:
            kind = getattr(problem, "kind", None)
            message = str(getattr(problem, "message", problem) or "")
        if kind == "required_item":
            item = message.removeprefix("Not answered: ").strip()
        elif message.startswith("Not answered: "):
            item = message[len("Not answered: "):].strip()
        else:
            continue
        if item:
            unanswered.append(item)
    return unanswered


def salvage_report_completion_text(report_path: str, problems: list) -> str:
    """The result text when a stopped mission keeps its report anyway.

    A report that is missing required answers is not a completed mission: the
    artifact is kept, but the result starts with ``ERROR: `` so the caller
    records the mission as failed. Only unverifiable claims still count as the
    old "completed with unverified citations" outcome.
    """
    problems = list(problems or [])
    if not problems:
        return cited_report_completion_text(report_path)
    heading = UNVERIFIED_CITATIONS_HEADING.lstrip("# ").strip()
    unanswered = _unanswered_required_items(problems)
    if unanswered:
        items = "; ".join(unanswered)
        return (
            f"ERROR: Partial report kept at {report_path}: {len(unanswered)} "
            f"required question(s) not answered: {items}. "
            f"See the '{heading}' section for the remaining problems."
        )
    return (
        f"{CITATION_SALVAGE_PREFIX} {report_path} was saved and kept as the mission "
        f"artifact, but {len(problems)} claim(s) could not be verified against "
        f"fetched sources; see the '{heading}' section."
    )


def mission_stopped_early(result: str | None) -> bool:
    """True when ``result`` says the mission was stopped, not that it finished."""
    return str(result or "").strip().lower().startswith(MISSION_STOPPED_PREFIXES)


def mission_paused(result: str | None) -> bool:
    """True when ``result`` says the mission paused cleanly and can resume."""
    return str(result or "").strip().lower().startswith(MISSION_PAUSED_PREFIXES)


def is_batch_placeholder(result: str | None) -> bool:
    """The loop's internal "[batch] <tool>" marker, which is not an answer."""
    text = str(result or "").strip()
    return text.startswith("[batch] ") and "\n" not in text


def should_persist_learning(result: str) -> bool:
    """
    Prevent meaningless results from being added to RAG.
    We don't want the LLM to learn that reading a file or failing a tool call is success.
    """
    if not result or result.strip() in ("None", "", "null"):
        return False
    # "SYSTEM ERROR: Inference failed..." and "MISSION TERMINATED: ..." used to
    # pass every check below, so missions whose model was down were stored as
    # completed (and their lesson as a success).
    if mission_stopped_early(result) or mission_paused(result) or is_batch_placeholder(result):
        return False
    result_lower = result.lower().strip()

    # Reject if the result is empty or just whitespace after stripping
    if len(result_lower) < 3:
        return False

    # Lint results with "issues found" are meaningful: the LLM found real problems.
    # Only reject if it's a tool execution error, not a diagnostic finding.
    if "lint issues found" in result_lower or "lint passed" in result_lower:
        return True

    # Reject pure error/exception strings that indicate infrastructure failures
    # rather than actual mission output from the LLM
    failure_indicators = [
        "tool execution failed",
        "traceback (most recent call last)",
    ]
    for indicator in failure_indicators:
        if indicator in result_lower:
            return False

    # Reject messages that start with "Error:" or "Failed:"; these are
    # infrastructure/tool error messages, not meaningful LLM summaries
    if re.match(r'^\s*(error|exception|failed)\s*:', result_lower):
        return False

    # Reject HTTP status codes standing alone (not embedded in natural language)
    if result_lower in ("400", "422", "500", "502", "503", "504"):
        return False

    # Reject pure schema/validation error wrappers
    if "schema error (422)" in result_lower:
        return False

    # Reject summaries that explicitly report the mission did NOT complete.
    # A build/implementation mission that ends with "Status: Incomplete -
    # interrupted by time limit" or "❌ Game code not written" / "❌ repo
    # creation not completed" is a failure report, not meaningful success
    # output, and must NOT be reported as a `completed` mission (false
    # positive). Genuine successes describe what was built/pushed, not what
    # was not.
    incompletion_indicators = [
        "incomplete",
        "interrupted by time limit",
        "interrupted by a time",
        "interrupted by a system timeout",
        "interrupted by system timeout",
        "interrupted by the timeout",
        "push was interrupted",
        "pushing to github was interrupted",
        "hit the time limit",
        "time limit exceeded",
        "timed out",
        "not completed",
        "was not completed",
        "not written",
        "not implemented",
        "not created",
        "not committed",
        "not pushed",
        "remains to be",
        "sync remains",
        "still remains",
        "only the repository",
        "did not complete",
        "did not produce",
        "did not finish",
        "was not finished",
        "no code was",
        "no files were",
    ]
    if any(ind in result_lower for ind in incompletion_indicators):
        return False

    read_only_patterns = ["read ", "lines from"]
    if all(p in result_lower for p in read_only_patterns):
        return False
    try:
        parsed = json.loads(result)
        if isinstance(parsed, dict) and "action" in parsed and "payload" in parsed and "result" not in parsed:
            return False
    except (json.JSONDecodeError, ValueError):
        pass
    return True


def _is_file_or_path_token(text: str, start: int, end: int) -> bool:
    """Whether a matched id is part of a file name or path, not a workspace mention.

    A prompt asking for ``raven-project-report.md`` must not resolve the
    ``raven-project-report`` workspace; neither should a path component.
    """
    if start > 0 and text[start - 1] in "/\\":
        return True
    if end < len(text) and text[end] in "/\\":
        return True
    return bool(
        end + 1 < len(text) and text[end] == "." and (text[end + 1].isalnum() or text[end + 1] == "_")
    )


def _mentions_workspace(query: str, workspace_id: str) -> bool:
    """Whether ``query`` names ``workspace_id`` as a whole word (any case)."""
    if len(workspace_id) < 3:
        return False
    pattern = rf"(?<![\w-]){re.escape(workspace_id)}(?![\w-])"
    return any(
        not _is_file_or_path_token(query, match.start(), match.end())
        for match in re.finditer(pattern, query, re.IGNORECASE)
    )


#: Explicit workspace directives, matched case-insensitively. The id may be
#: backticked and uses the workspace id charset: alphanumerics, hyphens and
#: underscores. Forms such as "in workspace" and "inside workspace" are covered
#: by the workspace keyword itself. Whether a match is an *explicit* directive
#: is decided by :func:`_parse_explicit_workspace_directive`.
_WORKSPACE_DIRECTIVE_RE = re.compile(
    r"\bworkspace(?P<sep>\s*:\s*|\s+)`?(?P<id>[A-Za-z0-9][A-Za-z0-9_-]*)`?",
    re.IGNORECASE,
)


def _parse_explicit_workspace_directive(query: str) -> str | None:
    """Return the id from the first explicit workspace directive in *query*.

    A colon (``workspace: <id>``) or backticks (``workspace `<id>```)
    explicitly mark the id. A bare ``workspace <id>`` is only explicit when the
    id is compound-shaped (contains ``-`` or ``_``): ordinary prose after the
    word "workspace" ("create a workspace and add tests") must never be
    mistaken for a directive.
    """
    if not query:
        return None
    for match in _WORKSPACE_DIRECTIVE_RE.finditer(query):
        wid = match.group("id")
        marked = ":" in match.group("sep") or "`" in match.group(0)
        if marked or "-" in wid or "_" in wid:
            return wid
    return None


async def resolve_mission_workspace(
    user_id: str,
    assigned_workspace_id: str | None = None,
    query: str | None = None,
) -> dict | None:
    """Resolve (or create) the workspace an agentic Raven mission should run in.

    - If ``assigned_workspace_id`` is given, resolve/bootstrap and return it.
    - Otherwise, if the mission is *system maintenance* on SharedLLM itself
      (editing/fixing its own code or logs), return the user's **Default
      Workspace** so Raven works there.
    - Otherwise (a project / new-build mission) return ``None``; do NOT fall back
      to the Default Workspace. Raven must acquire a dedicated workspace via
      ``WorkspaceCreateRequest`` (protocol Step 0). This keeps the Default
      Workspace reserved for system maintenance only.

    Workspaces are just sandboxed directories for running commands; they do NOT
    require a git repository unless one is explicitly requested (``create_repo``).
    """
    async def _resolve_one(wid: str) -> dict | None:
        try:
            async with shared_http_client() as client:
                res = await client.post(
                    f"{WORKSPACE_RUNTIME_SVC}/workspace/resolve",
                    json={"workspace_id": wid, "user_context": {"user": user_id, "is_admin": False}},
                    headers={"X-Internal-Secret": INTERNAL_SECRET},
                    timeout=aiohttp.ClientTimeout(total=10.0),
                )
                if res.status == 200:
                    return (await res.json()).get("workspace")
        except Exception as e:
            log.warning(f"[workspace] resolve {wid} failed: {e}")
        return None

    async def _create_one(wid: str) -> dict | None:
        """Create (or adopt) a local workspace owned by the mission's user.

        This used to call /workspaces/bootstrap, which refuses to create a
        workspace without a repo_url, so it failed with 400 every time.
        POST /workspaces is the call WorkspaceCreateRequest makes: idempotent,
        and it needs no repository.
        """
        try:
            async with shared_http_client() as client:
                res = await client.post(
                    f"{WORKSPACE_RUNTIME_SVC}/workspaces",
                    json={"id": wid, "display_name": wid, "scope": "user", "owner_user": user_id},
                    headers={"X-Internal-Secret": INTERNAL_SECRET},
                    timeout=aiohttp.ClientTimeout(total=20.0),
                )
                if res.status == 200:
                    return (await res.json()).get("workspace")
                log.warning(f"[workspace] create {wid} answered HTTP {res.status}")
        except Exception as e:
            log.warning(f"[workspace] create {wid} failed: {e}")
        return None

    if assigned_workspace_id:
        ws = await _resolve_one(assigned_workspace_id)
        if ws:
            return ws
        # Not found; create it as a plain local workspace (no repository).
        return await _create_one(assigned_workspace_id)

    # No assigned_workspace_id explicitly passed.
    if query:
        # Rule 1: an explicit workspace directive wins before any name matching.
        # ``workspace <id>``, ``in workspace <id>``, ``workspace: <id>`` or a
        # backticked id (case-insensitive). Use it if it exists; if it does not
        # exist, create it (same creation path as a fresh mission's workspace);
        # never fall back to a different existing workspace.
        directive_id = _parse_explicit_workspace_directive(query)
        if directive_id:
            ws = await _resolve_one(directive_id)
            if ws:
                log.info(f"[workspace] explicit directive: using existing workspace '{directive_id}'")
                return ws
            ws = await _create_one(directive_id)
            if ws:
                log.info(f"[workspace] created from directive: created workspace '{directive_id}'")
                return ws
            return None

        # Rule 2: free-text name matching only when there is no explicit
        # directive. Whole-token matching excludes id components within longer
        # hyphenated tokens. Prefer the longest matching id.
        try:
            async with shared_http_client() as client:
                lst = await client.get(
                    f"{WORKSPACE_RUNTIME_SVC}/workspaces",
                    params={"rag_user": user_id},
                    headers={"X-Internal-Secret": INTERNAL_SECRET},
                    timeout=aiohttp.ClientTimeout(total=10.0),
                )
                if lst.status == 200:
                    all_ws = (await lst.json()).get("workspaces", [])
                    matches: list[tuple[int, str, dict]] = []
                    for item in all_ws:
                        if isinstance(item, dict):
                            wid = item.get("id")
                            # Whole id only: a substring test sent any query
                            # saying "sermons" into the shared Sermon workspace.
                            if wid and wid != "default" and _mentions_workspace(query, str(wid)):
                                matches.append((len(str(wid)), str(wid), item))
                    if matches:
                        _, wid, item = max(matches, key=lambda match: match[0])
                        log.info(f"[workspace] auto-detected existing workspace '{wid}' referenced in mission query")
                        return item
        except Exception as e:
            log.warning(f"[workspace] Auto-detect mentioned workspace failed: {e}")

    # No assigned workspace. System-maintenance missions (fixing SharedLLM's own
    # code/logs) run in the user's Default Workspace. Everything else (building or
    # creating a new project) must NOT use the Default Workspace; return None so
    # Raven is forced to acquire a dedicated sandbox via WorkspaceCreateRequest.
    if is_system_maintenance_task(query):
        try:
            async with shared_http_client() as client:
                lst = await client.get(
                    f"{WORKSPACE_RUNTIME_SVC}/workspaces",
                    params={"rag_user": user_id},
                    headers={"X-Internal-Secret": INTERNAL_SECRET},
                    timeout=aiohttp.ClientTimeout(total=10.0),
                )
                workspaces = (await lst.json()).get("workspaces", []) if lst.status == 200 else []
        except Exception as e:
            log.warning(f"[workspace] list failed: {e}")
            workspaces = []
        for item in workspaces:
            if isinstance(item, dict) and item.get("is_default") and str(item.get("scope") or "user") == "user":
                return item
        for item in workspaces:
            if isinstance(item, dict) and item.get("available") and str(item.get("scope") or "user") == "user":
                return item
        return None

    # Project / new-build mission: no workspace pre-assigned. Returning None (rather
    # than the Default Workspace) forces Raven to create its own dedicated workspace
    # and prevents it from operating in the shared Default Workspace.
    return None


async def _is_blocked_for_repo(
    ws_id: str | None,
    created_workspaces: set[str],
    starting_ws_id: str | None,
) -> bool:
    """Return True if a NEW repository must NOT be created in ``ws_id``.

    A repo may only be created inside a workspace Raven acquired for itself via
    WorkspaceCreateRequest during this mission (tracked in ``created_workspaces``).
    Everything else (the mission's starting/default workspace, shared/system
    workspaces, or any workspace we cannot prove is Raven-created) is blocked.
    The check fails CLOSED: if we cannot confirm the workspace is Raven-created,
    repo creation is forbidden. Detection is by tracked id, never by name.
    """
    if not ws_id:
        return True
    if ws_id in created_workspaces:
        return False
    if ws_id == starting_ws_id:
        return True
    # Unknown workspace: attempt a metadata lookup to confirm it is a dedicated,
    # non-default user workspace. Any failure (e.g. auth/resolve error) fails closed.
    try:
        async with shared_http_client() as client:
            res = await client.post(
                f"{WORKSPACE_RUNTIME_SVC}/workspace/resolve",
                json={"workspace_id": ws_id, "user_context": {"user": "default", "is_admin": True}},
                headers={"X-Internal-Secret": INTERNAL_SECRET},
                timeout=aiohttp.ClientTimeout(total=10.0),
            )
            if res.status == 200:
                ws = (await res.json()).get("workspace") or {}
                if not ws.get("is_default") and str(ws.get("scope") or "").lower() != "system":
                    return False
    except Exception:
        pass
    return True


def _workspace_create_guard_message(assigned_ws: str | None, action: str) -> str | None:
    """Return an error message when a mission that already has an assigned workspace
    tries to create a new one via WorkspaceCreateRequest.

    Chained children and follow-ups inherit the parent's workspace and MUST run
    there; the model must never spawn a new sandbox and strand the mission's
    output outside the assigned workspace. Returns None when creation is allowed
    (no assigned workspace, or a non-create action).
    """
    if action == "workspacecreaterequest" and _has_valid_workspace_id(assigned_ws):
        return (
            f"This mission is already assigned workspace '{assigned_ws}'. "
            "Do NOT call WorkspaceCreateRequest. Use `workspace_id` "
            f"'{assigned_ws}' in EVERY WorkspaceFileWriteRequest / "
            "WorkspaceShellRequest / WorkspaceSettingsUpdateRequest, and "
            "operate inside that workspace for all file, shell, and git "
            "operations."
        )
    return None


async def _existing_workspace_ids() -> set[str] | None:
    """All workspace ids, or None when lookup fails (keep prior behavior)."""
    try:
        async with shared_http_client() as client:
            res = await client.get(
                f"{WORKSPACE_RUNTIME_SVC}/workspaces/internal/ids",
                headers={"X-Internal-Secret": INTERNAL_SECRET},
                timeout=aiohttp.ClientTimeout(total=10.0),
            )
            if res.status != 200:
                log.warning(f"[workspace] id list answered HTTP {res.status}")
                return None
            data = await res.json()
            ids = data.get("ids") if isinstance(data, dict) else None
            if not isinstance(ids, list):
                return None
            return {str(item) for item in ids if item}
    except Exception as e:
        log.warning(f"[workspace] id list failed: {e}")
        return None


def _fresh_workspace_suffix(mission_id: str | None) -> str:
    """Mission-scoped suffix for a workspace id that already exists."""
    raw = str(mission_id).strip() if mission_id else uuid.uuid4().hex[:16]
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", raw).strip("-")
    return slug or uuid.uuid4().hex[:16]


async def _fresh_workspace_id(
    requested_id: str,
    mission_id: str | None,
    created_workspaces: set[str],
    renamed_workspaces: dict[str, str],
) -> tuple[str, str | None]:
    """Return the id to create and the old id it replaced, if any.

    Every mission writes into a fresh workspace unless it was explicitly told
    to reuse one. ``POST /workspaces`` is idempotent, so reusing an existing id
    would silently inherit its old files. A first call for an existing id gets
    ``<id>-<mission id>``; retries by this same mission stay on that id.
    """
    requested = str(requested_id)
    if requested in renamed_workspaces:
        return renamed_workspaces[requested], None
    if requested in created_workspaces:
        return requested, None

    existing = await _existing_workspace_ids()
    if existing is None or requested not in existing:
        return requested, None

    base = _fresh_workspace_suffix(mission_id)
    candidate = f"{requested}-{base}"
    if existing is not None:
        while candidate in existing:
            candidate = f"{requested}-{base}-{uuid.uuid4().hex[:4]}"
    renamed_workspaces[requested] = candidate
    return candidate, requested


def _fresh_workspace_message(original_id: str, new_id: str) -> str:
    """The single sentence returned to the model when an id was made fresh."""
    return f"Workspace {original_id} already exists from an earlier run; created {new_id} for this mission."


def _created_workspace_id(exec_data: dict | None, payload: dict | None) -> str | None:
    """The workspace id the loop should adopt from a create response."""
    workspace = (exec_data or {}).get("workspace")
    if isinstance(workspace, dict) and workspace.get("id"):
        return str(workspace["id"])
    if isinstance(workspace, str) and workspace:
        return workspace
    if isinstance(payload, dict):
        created = payload.get("id") or payload.get("workspace_id")
        if created:
            return str(created)
    return None


async def _prepare_workspace_create_payload(
    payload: dict,
    *,
    owner_user: str,
    mission_id: str | None,
    assigned_ws: str | None,
    created_workspaces: set[str],
    renamed_workspaces: dict[str, str],
) -> tuple[dict, str | None, str | None]:
    """Normalize a WorkspaceCreateRequest and make an existing id mission-fresh.

    Returns ``(payload, replaced_id, new_id)``. ``replaced_id`` is set only on
    the first create for a pre-existing id so the tool result can tell the
    model which id to use from then on.
    """
    wid = payload.get("id") or payload.get("workspace_id")
    display = (
        payload.get("display_name")
        or payload.get("name")
        or payload.get("displayName")
        or str(wid or "")
    )
    if not wid:
        wid = display
    if wid:
        slug = re.sub(r"[^a-zA-Z0-9_\-]+", "-", str(wid).strip().lower()).strip("-")
        if slug:
            wid = slug
    if not wid:
        wid = uuid.uuid4().hex[:16]

    replaced_id = None
    if not _workspace_create_guard_message(assigned_ws, "workspacecreaterequest"):
        wid, replaced_id = await _fresh_workspace_id(
            str(wid), mission_id, created_workspaces, renamed_workspaces
        )

    display_final = str(display) if display else str(wid)
    if replaced_id and display_final == replaced_id:
        display_final = str(wid)
    return (
        {
            "id": str(wid),
            "display_name": display_final,
            "scope": payload.get("scope") or "user",
            "owner_user": owner_user,
            "description": payload.get("description") or "",
            "is_default": False,
        },
        replaced_id,
        str(wid) if replaced_id else None,
    )


def _extract_repo_name_from_cmd(cmd: str | None) -> str | None:
    """Extract the repository name from a ``gh repo create <name> [flags]`` shell
    command (Raven usually runs ``gh`` via the shell, not the dedicated tool)."""
    if not cmd:
        return None
    try:
        toks = shlex.split(cmd)
    except ValueError:
        toks = cmd.split()
    value_flags = {
        "--source", "-s", "--description", "-d", "--homepage", "-h",
        "--team", "-t", "--template", "--license", "-l", "--gitignore",
    }
    for i, t in enumerate(toks):
        if t == "create" and i >= 1 and toks[i - 1] == "repo":
            j = i + 1
            while j < len(toks):
                a = toks[j]
                if a.startswith("-"):
                    if a in value_flags and j + 1 < len(toks):
                        j += 2
                        continue
                    j += 1
                    continue
                return a
            return None
    return None


async def _shell_out(workspace_id: str, uc: dict, command: str) -> str | None:
    """Run a shell command in the workspace and return trimmed stdout, or None."""
    try:
        async with shared_http_client() as client:
            res = await client.post(
                f"{EXECUTION_SVC}/execute/workspace_shell",
                json={"workspace_id": workspace_id, "command": command, "user_context": uc},
                headers={"X-Internal-Secret": INTERNAL_SECRET},
                timeout=aiohttp.ClientTimeout(total=30.0),
            )
            if res.status != 200:
                return None
            # The shell result's actual command output lives in `detail.stdout`,
            # NOT in `message` (which is just a status string like
            # "Command executed successfully: ..."). Reading `message` would
            # wire garbage into repo_url and break the workspace<->repo binding.
            data = await res.json()
            detail = data.get("detail") or {}
            out = detail.get("stdout", "") or ""
            return "\n".join(ln.strip() for ln in out.splitlines() if ln.strip())
    except Exception:
        return None


async def _autowire_created_repo(
    workspace_id: str,
    creds: ResolvedCredentials,
    repo_cmd: str | None = None,
    exec_data: dict | None = None,
) -> None:
    """After a successful ``gh repo create`` inside a workspace, fetch the new
    remote and bind it to the workspace settings (repo_url / git_remote /
    default_branch). This guarantees the workspace's "Source Repository" is
    populated even if the model forgets to call WorkspaceSettingsUpdateRequest.

    The repo URL is taken from the ``repo_create`` tool RESULT first (the git
    handler returns the created clone URL), which is authoritative and avoids a
    second GitHub round-trip. Only if that is missing do we fall back to
    ``gh repo view <name>`` (retry once to absorb propagation lag), and finally
    to the workspace's configured git remote.

    Best-effort: any failure is logged and ignored so it never blocks the mission.
    """
    try:
        async with shared_http_client() as client:
            res = await client.post(
                f"{WORKSPACE_RUNTIME_SVC}/workspace/resolve",
                json={"workspace_id": workspace_id, "user_context": {"user": creds.user, "is_admin": creds.is_admin}},
                headers={"X-Internal-Secret": INTERNAL_SECRET},
                timeout=aiohttp.ClientTimeout(total=10.0),
            )
            if res.status != 200:
                return
            ws = (await res.json()).get("workspace") or {}
            if ws.get("repo_url"):
                return  # already wired
        uc = {
            "user": creds.user,
            "is_admin": creds.is_admin,
            "api_key": creds.api_key,
            "github_token": creds.github_token,
            "git_token": creds.git_token,
        }

        url: str | None = None
        # 1) Prefer the URL the repo_create tool already returned.
        if isinstance(exec_data, dict):
            _ed = exec_data.get("detail") if isinstance(exec_data.get("detail"), dict) else exec_data
            url = (_ed or {}).get("repo_url") or exec_data.get("repo_url")

        # 2) Fallback: resolve via gh repo view (retry once for propagation lag).
        if not url:
            name = _extract_repo_name_from_cmd(repo_cmd)
            if name:
                out = await _shell_out(workspace_id, uc, f"gh repo view {name} --json url -q .url")
                if not out:
                    import asyncio
                    await asyncio.sleep(2.0)
                    out = await _shell_out(workspace_id, uc, f"gh repo view {name} --json url -q .url")
                if out:
                    url = out.strip().strip('"').strip("'")

        # 3) Last resort: whatever remote is configured now.
        if not url:
            out = await _shell_out(workspace_id, uc, "git remote get-url origin 2>/dev/null")
            if out:
                url = out.strip().strip('"').strip("'")

        if not url:
            return
        async with shared_http_client() as client:
            await client.patch(
                f"{WORKSPACE_RUNTIME_SVC}/workspaces/{workspace_id}",
                json={"repo_url": url, "git_remote": "origin", "default_branch": "main"},
                headers={"X-Internal-Secret": INTERNAL_SECRET},
                timeout=aiohttp.ClientTimeout(total=15.0),
            )
        log.info(f"[AgentLoop] Auto-wired repo {url} to workspace {workspace_id}")
    except Exception as e:
        log.warning(f"[AgentLoop] Auto-wire repo failed for {workspace_id}: {e}")


def normalize_audit_log(audit_log: list[dict]) -> list[dict]:
    normalized = []

    pending_actions: list[dict[str, Any]] = []
    current_action = None
    current_action_payload = None

    for ev in audit_log:
        ev_type = ev.get("type")
        ev_data = ev.get("data")
        timestamp = ev.get("timestamp")

        if ev_type == "action":
            tool_name = str(ev_data).replace("Executing Tool: ", "").strip()
            current_action = tool_name
            current_action_payload = None
            pending_actions.append({"tool": tool_name, "payload": None})

        elif ev_type == "action_payload":
            try:
                parsed_payload = json.loads(ev_data) if isinstance(ev_data, str) else ev_data
            except Exception:
                parsed_payload = ev_data
            current_action_payload = parsed_payload
            for pending in reversed(pending_actions):
                if pending.get("payload") is None:
                    pending["payload"] = parsed_payload
                    break

        elif ev_type in ("result_success", "result_error"):
            if pending_actions:
                pending = pending_actions.pop(0)
                current_action = pending.get("tool") or current_action
                current_action_payload = pending.get("payload", current_action_payload)

            summary_msg = f"Executed {current_action}" if current_action else "Executed tool"

            if current_action == "workspacefilewriterequest" and isinstance(current_action_payload, dict):
                path = current_action_payload.get("path") or current_action_payload.get("relative_path") or "file"
                content = current_action_payload.get("content") or ""
                lines_count = len(str(content).splitlines())
                summary_msg = f"Wrote {path} ({lines_count} lines)"

            elif current_action == "workspaceshellrequest" and isinstance(current_action_payload, dict):
                cmd = current_action_payload.get("command") or ""
                summary_msg = f"Shell command: `{cmd[:60]}`"

            elif current_action == "workspacegitcommitrequest" and isinstance(current_action_payload, dict):
                msg = current_action_payload.get("message") or ""
                summary_msg = f"Git commit: \"{msg[:50]}\""

            elif current_action == "workspacegitpushrequest":
                summary_msg = "Git push"

            elif current_action == "workspacegitpullrequest":
                summary_msg = "Git pull"

            elif current_action == "workspacesearchrequest" and isinstance(current_action_payload, dict):
                q = current_action_payload.get("query") or ""
                summary_msg = f"Search Query: `{q}`"

            is_success = (ev_type == "result_success")
            res_str = str(ev_data).strip()
            if not is_success:
                summary_msg += f" (failed: {res_str[:120]})"
            else:
                try:
                    res_json = json.loads(res_str)
                    if isinstance(res_json, dict):
                        if "lint" in res_json:
                            passed = all(item.get("passed", True) for item in res_json["lint"])
                            summary_msg += f" (Lint: {'passed' if passed else 'failed'})"
                        elif "pytest" in res_json:
                            passed = res_json["pytest"].get("passed", False)
                            summary_msg += f" (Tests: {'passed' if passed else 'failed'})"
                except Exception:
                    pass

            # Persist the tool payload as VALID JSON (not a Python `repr`, which
            # uses single quotes and is un-parseable by json.loads). This is what
            # the history-reconstruction path re-ingests; if it is stored as a
            # repr (or dropped) the reconstruction emits `{"action": ...,
            # "payload": null}` assistant turns that poison the model into
            # mirroring the malformed `null` payload, the exact failure seen on
            # "Tweak or Fix Results" refinements.
            if current_action_payload is not None and not isinstance(current_action_payload, str):
                _payload_store = json.dumps(current_action_payload)
            elif current_action_payload is not None:
                _payload_store = current_action_payload
            else:
                _payload_store = None
            normalized.append({
                "type": ev_type,
                "data": summary_msg,
                "timestamp": timestamp,
                "raw_type": ev_type,
                "raw_data": res_str[:400],
                "tool": current_action,
                "payload": _payload_store
            })

            current_action = None
            current_action_payload = None

        elif ev_type == "system":
            normalized.append({
                "type": "system",
                "data": ev_data,
                "timestamp": timestamp
            })

        elif ev_type == "reasoning":
            pass

    return normalized


#: Streamed tokens are written in batches of about this much text or time.
REASONING_FLUSH_CHARS = 500
REASONING_FLUSH_SECONDS = 0.25
#: The newest events a mission's replayable history keeps.
MISSION_HISTORY_MAX = 5000


def mission_time_limit(settings: dict | None) -> float:
    """A mission's wall-clock cap in seconds (``raven_max_total_seconds``,
    Config DB); 0 or less means no cap (infinity). The loop checks it between
    steps and the worker enforces it from outside (background_worker)."""
    try:
        limit = int(str((settings or {}).get("raven_max_total_seconds", RAVEN_MAX_TOTAL_SECONDS)).strip())
    except (ValueError, TypeError):
        limit = RAVEN_MAX_TOTAL_SECONDS
    return float("inf") if limit <= 0 else limit


#: One .raven/events shard file holds at most this many characters, so a long
#: mission that never hits a checkpoint cannot end up with an unwritable file.
RAVEN_EVENT_SHARD_BYTES = 512_000

#: Flush the event buffer once this much raw text is pending, even between
#: audit checkpoints, so iterations are not lost to a later crash.
RAVEN_EVENT_FLUSH_BYTES = 400_000


def _event_json(event_obj: object) -> str:
    """Serialize one mission event, never raising.

    Anything json cannot express (a set, bytes, an arbitrary object) becomes a
    string with ``default=str``; a still-failing object degrades to ``repr``,
    because losing a whole shard to one malformed event is what once cut a
    mission's event log off after every iteration so far.
    """
    try:
        return json.dumps(event_obj, default=str)
    except Exception:
        try:
            return json.dumps(
                {"type": "data", "data": f"<unserializable event: {event_obj!r}>"},
                default=str,
            )
        except Exception:
            return f"<unserializable event: {event_obj!r}>"


def _event_json_bytes(event_obj: object) -> int:
    """Size of the serialized event, with a string fallback on failure."""
    text = _event_json(event_obj)
    try:
        return len(text)
    except Exception:
        return 0


class MissionEventStream:
    """A mission's audit log and live stream (Redis history + pub/sub).

    ``data`` is coerced to text because the providers stream content parts
    (``{"type": "content", "text": ...}``) through the same callback that
    everything else uses for strings. Written through uncoerced, that object
    reached the reader and crashed the whole live trace with React error #31
    ("objects are not valid as a React child") the moment a mission streamed
    its first token.

    Streamed tokens ("reasoning") are batched: one history entry, publish and
    render per token made a long mission's log tens of thousands of entries.
    Any other event flushes the batch first, so order is kept.
    """

    def __init__(self, mission_id: int | None, audit_log: list[dict]):
        self.mission_id = mission_id
        self.audit_log = audit_log
        self._buf: list[str] = []
        self._len = 0
        self._since = time.monotonic()
        self._file_buf: list[dict] = []
        self._file_bytes = 0
        self._file_seq = 0

    async def event(self, event_type: str, data: Any) -> None:
        if not self.mission_id:
            return
        if event_type == "reasoning":
            self._buf.append(event_text(data))
            self._len += len(self._buf[-1])
            if self._len < REASONING_FLUSH_CHARS and time.monotonic() - self._since < REASONING_FLUSH_SECONDS:
                return
            await self.flush()
            return
        await self.flush()
        await self._write({"type": event_type, "data": event_text(data), "timestamp": time.time()})

    async def flush(self) -> None:
        if not self._buf:
            return
        text = "".join(self._buf)
        self._buf.clear()
        self._len = 0
        self._since = time.monotonic()
        await self._write({"type": "reasoning", "data": text, "timestamp": time.time()})

    async def _write(self, msg_obj: dict) -> None:
        self.audit_log.append(msg_obj)
        self._file_buf.append(msg_obj)
        self._file_bytes += _event_json_bytes(msg_obj)
        global _stream_redis
        if not _stream_redis:
            _stream_redis = redis.from_url(REDIS_URL, decode_responses=True)
        try:
            msg_str = _event_json(msg_obj)
            history_key = f"raven:mission:history:{self.mission_id}"
            await _stream_redis.rpush(history_key, msg_str)  # type: ignore[reportGeneralTypeIssues]
            await _stream_redis.ltrim(history_key, -MISSION_HISTORY_MAX, -1)
            await _stream_redis.expire(history_key, 86400)
            await _stream_redis.publish(f"raven:mission:stream:{self.mission_id}", msg_str)
        except Exception as e:
            log.warning(f"Failed to stream event: {e}")

    def record_raw(self, event_type: str, payload: dict) -> None:
        """Append a raw event to the file buffer only (not audit_log, not Redis).

        Used for tool results that may carry large ``full_content``; the full
        bytes are saved separately under ``.sources/`` and this buffer tracks
        what happened for the workspace-level event log.
        """
        entry = {"type": event_type, "data": payload, "timestamp": time.time()}
        self._file_buf.append(entry)
        self._file_bytes += _event_json_bytes(entry)

    async def flush_to_workspace(self, workspace_id, user_context) -> None:
        """Write the file buffer as JSON Lines to ``.raven/events/``.

        Never raises. Each shard (capped by ``RAVEN_EVENT_SHARD_BYTES``) is
        written at its own seq; only the events whose shards actually landed
        leave the buffer, so a failed write retries later without losing what
        an earlier shard already persisted or dropping past events. One
        unserializable event degrades to a string stub instead of poisoning
        every later flush, which once cut a mission's event log off mid-run.
        Seq only goes up so earlier chunks are never overwritten.
        """
        if not self.mission_id or not workspace_id or not self._file_buf:
            return
        try:
            texts = [_event_json(ev) for ev in self._file_buf]
            written = 0
            idx = 0
            while idx < len(texts):
                seq = self._file_seq
                shard: list[str] = []
                size = 0
                taken = 0
                while idx < len(texts):
                    text_len = len(texts[idx])
                    if shard and size + text_len + 1 > RAVEN_EVENT_SHARD_BYTES:
                        break
                    shard.append(texts[idx])
                    size += text_len + 1
                    taken += 1
                    idx += 1
                lines = "\n".join(shard) + "\n"
                filename = f".raven/events/mission-{self.mission_id}-{seq:05d}.jsonl"
                if not await _workspace_write_raw(workspace_id, filename, lines, user_context):
                    log.warning(
                        f"[AgentLoop] Failed to flush mission events to {filename}; "
                        f"{len(texts) - written} events retained for retry"
                    )
                    break
                self._file_seq += 1
                written += taken
            if written:
                del self._file_buf[:written]
                self._file_bytes = sum(_event_json_bytes(ev) for ev in self._file_buf)
        except Exception as e:
            log.warning(f"[AgentLoop] flush_to_workspace failed: {e}")


# --- FUEL GAUGE (token-based context budgeting) ---
# Estimate tokens from text length using 4 chars/token + 10% margin.
# Matches the estimator in prompt_budget.py; no real tokenizer dependency exists.
_FUEL_EST_CHARS_PER_TOKEN = 4
_FUEL_TOKEN_MARGIN = 1.1

# Context overflow error signatures (detected from provider error messages)
_FUEL_CONTEXT_OVERFLOW_PATTERNS = (
    "exceeds the available context size",
    "exceed_context_size_error",
    "context_length_exceeded",
    "context length",
)


def _estimate_tokens(text: str) -> int:
    """Estimate token count from character length."""
    if not text:
        return 0
    return int(len(text) / _FUEL_EST_CHARS_PER_TOKEN * _FUEL_TOKEN_MARGIN)


def _conversation_token_budget(conv: list[dict]) -> int:
    """Estimate total tokens in a conversation list."""
    return sum(_estimate_tokens(m.get("content", "") or "") for m in conv)


#: JetBrains NeurIPS observation-masking pattern: the newest turns stay whole,
#: older bulky tool output becomes a one-line stub before heavier compaction runs.
OBSERVATION_MASK_KEEP_RECENT = 4
OBSERVATION_MASK_MIN_CHARS = 600


def _observation_stub(content: str) -> str:
    """One line naming what an old tool observation was and how big it was."""
    action, status = "tool", "unknown"
    body = content
    if "LAST TOOL RESULT:" in content:
        body = content.split("LAST TOOL RESULT:", 1)[1].strip()
    try:
        parsed = json.loads(body)
        if isinstance(parsed, dict):
            action = str(parsed.get("action") or parsed.get("tool") or action)
            status = str(parsed.get("status") or status)
    except Exception:
        for line in body.splitlines():
            if "->" in line:
                action = line.strip()[:80]
                break
    return f"[masked observation: {action} -> {status}, {len(content)} chars]"


def _is_tool_observation(message: dict) -> bool:
    if message.get("role") != "user":
        return False
    content = str(message.get("content") or "")
    if content.lstrip().startswith(("MISSION LOCK", "MISSION CONTEXT")):
        return False
    return (
        "LAST TOOL RESULT:" in content
        or content.lstrip().startswith(("{", "["))
        or content.lstrip().startswith("TOOL RESULT")
    )


def _mask_observations(conv: list[dict], keep_recent: int = OBSERVATION_MASK_KEEP_RECENT) -> list[dict]:
    """Mask old bulky tool observations, keeping the newest ``keep_recent`` turns."""
    assistant_positions = [i for i, m in enumerate(conv) if m.get("role") == "assistant"]
    if len(assistant_positions) <= keep_recent:
        return conv
    boundary = assistant_positions[-keep_recent]
    out: list[dict] = []
    for i, message in enumerate(conv):
        content = str(message.get("content") or "")
        if (
            i < boundary
            and len(content) > OBSERVATION_MASK_MIN_CHARS
            and _is_tool_observation(message)
        ):
            out.append({"role": "user", "content": _observation_stub(content)})
        else:
            out.append(message)
    return out


def _stub_old_turns(conv: list[dict]) -> list[dict]:
    """Replace old assistant file writes and large tool results with stubs.

    The most recent assistant turn stays whole; all prior assistant turns
    have their content replaced with a concise summary. Large user tool
    results (>3000 chars) are also stubbed to save context for later turns.
    """
    result = []
    last_assistant_idx = None
    last_user_idx = None
    # The newest assistant turn and the newest user turn (the current tool result) stay whole.
    for i in range(len(conv) - 1, -1, -1):
        if last_assistant_idx is None and conv[i].get("role") == "assistant":
            last_assistant_idx = i
        if last_user_idx is None and conv[i].get("role") == "user":
            last_user_idx = i
        if last_assistant_idx is not None and last_user_idx is not None:
            break

    for i, m in enumerate(conv):
        role = m.get("role", "")
        content = m.get("content", "") or ""
        if role == "assistant" and i != last_assistant_idx:
            # Stub old assistant turns: preserve the action summary but drop file contents
            stub_lines = []
            for line in content.split("\n"):
                stripped = line.strip()
                if stripped.startswith("```"):
                    continue
                if stripped:
                    stub_lines.append(stripped[:200])
            stubbed = "\n".join(stub_lines)[:150]
            if not stubbed:
                stubbed = "assistant: [previous turn stubbed]"
            result.append({"role": role, "content": stubbed})
        elif role == "user" and i != last_user_idx and len(content) > 3000:
            # Stub large tool results but keep the role and a hint
            result.append({"role": role, "content": f"[tool result: {len(content)} chars, truncated for context]"})
        else:
            result.append(m)
    return result


def _is_context_overflow_error(error_msg: str) -> bool:
    """Check if an error indicates the conversation exceeded the context window."""
    lower = error_msg.lower()
    return any(p in lower for p in _FUEL_CONTEXT_OVERFLOW_PATTERNS)


def _is_preempted_provider_error(error: Exception) -> bool:
    """True when the provider rejected inference because a higher-priority job preempted it.

    The local inference server signals preemption with a structured error like
    ``{'type': 'preempted', 'message': 'Interrupted for a voice request; retry later.'}``.
    Match the structured type when present and fall back to the message text so the
    retry loop never burns attempts on a preemption.
    """
    for arg in getattr(error, "args", ()):
        if isinstance(arg, dict) and str(arg.get("type", "")).strip().lower() == "preempted":
            return True
    text = str(error).lower()
    return "preempted" in text and ("voice request" in text or "retry later" in text or "'type': 'preempted'" in text or '"type": "preempted"' in text)


def _compact_conversation(conv: list[dict], mission_vram_params: dict | None = None) -> list[dict]:
    """Token-based conversation compaction with bounded mission log note.

    Budget = num_ctx - num_predict - 1024-token reserve.
    When system + messages exceed 70% of budget, older turns are compacted
    into a single bounded "Mission log so far" note appended to system.
    The most recent ~35% of budget is kept verbatim (at least 2 turns).
    """
    # Compute budget from VRAM params
    if mission_vram_params:
        num_ctx = int(mission_vram_params.get("num_ctx", 16384))
        num_predict = int(mission_vram_params.get("num_predict", 3072))
        budget = num_ctx - num_predict - 1024
    else:
        budget = 16384 - 3072 - 1024  # default fallback

    if budget <= 0:
        budget = 8192  # safety floor

    # JetBrains observation masking first: cheap, lossless for the last turns,
    # and often removes enough bulk that heavier compaction is unnecessary.
    conv = _mask_observations(conv)
    total_tokens = _conversation_token_budget(conv)

    # Check if compaction is needed (70% threshold)
    if total_tokens <= int(budget * 0.70):
        return conv

    system_msgs = [m for m in conv if m.get("role") == "system"]
    system_msg = system_msgs[0] if system_msgs else None
    # MISSION LOCK + plan (and the rolling mission log appended to it) is pinned:
    # never dropped, and never folded into the static system prefix.
    pinned = next(
        (
            m for m in conv
            if m.get("role") == "user"
            and str(m.get("content") or "").lstrip().startswith(("MISSION LOCK", "MISSION CONTEXT"))
        ),
        None,
    )
    # Old file writes and big old tool results become short stubs before anything is dropped.
    body = _stub_old_turns([
        m for m in conv if m.get("role") != "system" and m is not pinned
    ])

    if len(body) < 2:
        return conv

    # Keep recent turns within ~50% of the REMAINING budget after system + pinned.
    system_tokens = _estimate_tokens(system_msg.get("content", "") or "") if system_msg else 0
    pinned_tokens = _estimate_tokens(pinned.get("content", "") or "") if pinned else 0
    remaining_budget = max(1000, budget - system_tokens - pinned_tokens)
    keep_token_budget = max(2000, int(remaining_budget * 0.50))

    # Always keep the newest message in recent so a trailing user observation
    # is never dropped (which would leave the conversation ending on assistant,
    # causing llama-server to emit </s> / empty output on retry).
    # Walk older messages contiguously: as soon as adding one would exceed the
    # budget, break and put that message + all earlier ones into older.
    recent = [body[-1]]
    kept_tokens = _estimate_tokens(body[-1].get("content", "") or "")
    older = []
    for i, m in enumerate(reversed(body[:-1])):
        t = _estimate_tokens(m.get("content", "") or "")
        if kept_tokens + t > keep_token_budget:
            # Contiguous tail: this message and everything before it go to older.
            older = list(reversed(body[: len(body) - 1 - i]))
            break
        recent.append(m)
        kept_tokens += t

    recent.reverse()  # restore original (ascending) order
    older.reverse()

    # Build bounded mission log note (cap ~1500 tokens)
    note_cap_tokens = 1500
    note_lines = []
    note_tokens = 0
    # Newest first, so the entries closest to now survive the cap; shown oldest first.
    for m in reversed(older):
        role = m.get("role", "user")
        content = m.get("content", "") or ""
        t = _estimate_tokens(content)
        if note_tokens + t > note_cap_tokens and note_lines:
            break
        # Truncate long entries to fit budget
        max_chars = int((note_cap_tokens - note_tokens) * _FUEL_EST_CHARS_PER_TOKEN / _FUEL_TOKEN_MARGIN)
        if len(content) > max_chars and max_chars > 50:
            note_lines.append(f"[{role}] {content[:max_chars]}...")
        else:
            note_lines.append(f"[{role}] {content}")
        note_tokens += t

    note_lines.reverse()
    compact_note = (
        "MISSION LOG SO FAR (preserved learnings; do not re-derive):\n"
        + "\n".join(note_lines)
    )

    # conversation[0] stays byte-for-byte static so llama-server keeps the system
    # KV prefix warm. The growing mission log lives in the pinned dynamic message.
    result: list[dict] = []
    if system_msg is not None:
        result.append(system_msg)
    pinned_content = str(pinned.get("content") or "") if pinned else "MISSION CONTEXT:"
    pinned_content = re.sub(
        r"\n\nMISSION LOG SO FAR.*",
        "",
        pinned_content,
        flags=re.DOTALL,
    )
    result.append({"role": "user", "content": pinned_content + "\n\n" + compact_note})
    result.extend(recent)

    # Irreducible-context floor: if compaction freed under 10% and is still over
    # threshold, further rewriting cannot help. Return the masked conversation
    # unchanged and let the overflow path hard-compact once, instead of looping
    # lossy rebuilds every iteration.
    post_tokens = _conversation_token_budget(result)
    if (
        total_tokens > 0
        and (total_tokens - post_tokens) / total_tokens < 0.10
        and post_tokens >= int(budget * 0.70)
    ):
        log.warning(
            "[AgentLoop] Compaction floor reached (%s -> %s tokens, under 10%% freed); "
            "not re-compacting this conversation.",
            total_tokens,
            post_tokens,
        )
        return conv
    return result


def _hard_compact_conversation(
    conversation: list[dict], query: str, fuel_budget: int
) -> list[dict]:
    """Emergency compaction after a real context-overflow error.

    The static system message is preserved byte-for-byte, and ``MISSION LOCK``
    plus the active plan is pinned so it can never be dropped on overflow.
    """
    system_msgs = [m for m in conversation if m.get("role") == "system"]
    system_msg = system_msgs[0] if system_msgs else conversation[0]
    body_msgs = [m for m in conversation if m.get("role") != "system"]
    pinned = next(
        (
            m for m in body_msgs
            if m.get("role") == "user"
            and str(m.get("content") or "").lstrip().startswith(("MISSION LOCK", "MISSION CONTEXT"))
        ),
        {"role": "user", "content": f"MISSION LOCK: {query}"},
    )
    # Account for the static system prefix and the pinned mission lock before
    # deciding how many recent turns fit.
    system_tokens = _estimate_tokens(system_msg.get("content", "") or "")
    pinned_tokens = _estimate_tokens(pinned.get("content", "") or "")
    hard_keep_tokens = max(500, int(fuel_budget * 0.50) - system_tokens - pinned_tokens)
    hard_kept = []
    hard_tokens = 0
    for m in reversed([m for m in body_msgs if m is not pinned]):
        t = _estimate_tokens(m.get("content", "") or "")
        if hard_tokens + t <= hard_keep_tokens:
            hard_kept.append(m)
            hard_tokens += t
        if len(hard_kept) >= 4:  # cap at 4 most recent turns
            break
    hard_kept.reverse()
    if not hard_kept and len(body_msgs) > 1:
        # The newest turn alone is too big: keep its tail so the current
        # tool result is never lost.
        newest = dict(body_msgs[-1])
        keep_chars = int(hard_keep_tokens * _FUEL_EST_CHARS_PER_TOKEN / _FUEL_TOKEN_MARGIN)
        newest["content"] = "[truncated]\n" + (newest.get("content", "") or "")[-keep_chars:]
        hard_kept = [newest]
    return _no_consecutive_user([system_msg, pinned, *hard_kept])


_WORKSPACE_CREATE_PLAN_STEP = re.compile(r"^[ \t]*(\d+)[.)]?[ \t]+WORKSPACE_CREATE\b", re.IGNORECASE)


def _plan_avoid_duplicate_workspace(plan: str, workspace_id: str | None) -> str:
    """Rewrite a generated plan so it never creates a workspace it already has.

    A mission that already has a workspace (dispatched from a workspace chat, or a
    chain inheriting the parent's) must plan against that workspace: the runtime
    resolves it and forbids a second create. The planner's generic rule covers the
    prose; this check keeps a drifted generated plan from reintroducing a create
    step that would spawn a throwaway ``raven-<project>`` workspace instead of
    working in the workspace the mission already belongs to.
    """
    if not workspace_id or "WORKSPACE_CREATE" not in plan.upper():
        return plan
    kept: list[str] = []
    for line in plan.splitlines():
        step = _WORKSPACE_CREATE_PLAN_STEP.match(line)
        if step:
            kept.append(f"{step.group(1)}. Use the assigned workspace '{workspace_id}' for this step; do NOT create another.")
            continue
        kept.append(line)
    return "\n".join(kept)


async def AgentLoop(query: str, selected_model: str, full_system: str, short_term: list, rag_user: str, creds: ResolvedCredentials, mission_id: int | None = None, rag_context: str = "", show_thinking: bool = False, workspace_id: str | None = None, history_log: str | None = None) -> Any:
    full_audit_log: list[dict] = []
    events = MissionEventStream(mission_id, full_audit_log)
    stream_event = events.event
    _flush_reasoning = events.flush

    async def _persist_sections_state(total: int, answered: int) -> None:
        """Mirror live section progress into the mission's Redis state blob.

        The mission view (GET /api/raven/missions/{id}) turns this into
        ``sections_total``/``sections_answered`` so the IDE can show
        "2 of 3 answered" without parsing the report. Best effort: a Redis
        hiccup never blocks a mission.
        """
        if not mission_id:
            return
        global _stream_redis
        try:
            if not _stream_redis:
                _stream_redis = redis.from_url(REDIS_URL, decode_responses=True)
            await _stream_redis.set(
                f"raven:mission:sections:{mission_id}",
                json.dumps({"total": total, "answered": answered}),
                ex=86400,
            )
        except Exception as e:
            log.warning(f"[AgentLoop] Failed to persist section state: {e}")

    # Two-tier Self-Improvement Memory: shared System SIM (admin rules filtered
    # by the caller's role) plus exactly this caller's User SIM. It goes in the
    # pinned dynamic message, never the static system prefix: the prefix must
    # stay byte-for-byte identical across every mission iteration so the local
    # llama-server can keep its KV cache warm.
    sim_items: list[dict] = []
    sim_context = ""
    try:
        from services.gateway.trainer import sim as sim_mem

        sim_block, sim_items = await sim_mem.context_for_turn(
            user_id=str(rag_user or "default"),
            harness="raven",
            query=query,
            model=selected_model,
            is_admin=bool(getattr(creds, "is_admin", False)),
            k=8,
        )
        if sim_block:
            sim_context = (
                "[Self-Improvement Memory]\n"
                "Shared System lessons and this user's own lessons. Apply one only when its "
                "situation matches this mission; a retired or regressed fix is never shown.\n"
                f"{sim_block}"
            )
    except Exception as e:
        log.debug(f"[AgentLoop] SIM query skipped: {e}")

    async def _record_loop_probe(iter_num: int, goal: str, outcome: str, directive: str) -> None:
        """Persist a structured, pullable record of a detected no-progress loop
        to raven:mission:loopstate:{mission_id} so an operator (or Raven on a
        resumed run) can inspect exactly what was looping and what the last error
        was. Best-effort: failures are logged, never raised."""
        try:
            from services.gateway.trainer import sim as sim_mem

            await sim_mem.record_failure_lesson(
                user_id=str(rag_user or "default"),
                harness="raven",
                category="loop_stall",
                signature=f"{goal}::{outcome}",
                rationale=f"The mission repeated `{goal}` with the same outcome ({outcome}).",
                rule=directive,
                observed_outcome=outcome,
                model=selected_model,
                domain=str(query or "")[:200],
            )
        except Exception as e:
            log.debug(f"[AgentLoop] SIM loop-stall record skipped: {e}")
        if not mission_id:
            return
        try:
            import json as _json
            import time as _time
            r = await _get_redis_cmd()
            rec = {
                "type": "loop_probe",
                "iteration": iter_num,
                "goal": goal,
                "outcome_fingerprint": outcome,
                "directive": directive,
                "timestamp": _time.time(),
            }
            from collections.abc import Awaitable
            from typing import cast
            res1 = r.rpush(f"raven:mission:loopstate:{mission_id}", _json.dumps(rec))
            await cast(Awaitable[Any], res1)
            res2 = r.expire(f"raven:mission:loopstate:{mission_id}", 86400)
            await cast(Awaitable[Any], res2)
        except Exception as e:
            log.warning(f"[AgentLoop] loop-probe record failed: {e}")

    # 0. Resolve the workspace this agentic mission runs in.
    # If the task assigned an existing workspace we use it and ENFORCE it: the model
    # may never create a new workspace for such a mission (chained children and
    # follow-ups must reuse the parent's workspace; see the guard at dispatch).
    # Otherwise we resolve (or fall back to) a workspace, and Raven itself decides
    # (via the WorkspaceCreateRequest tool described in its protocol) whether a
    # project mission needs its own dedicated sandbox. The gateway only supplies the means.
    try:
        _ws = await resolve_mission_workspace(rag_user, workspace_id, query=query)
    except Exception as e:
        log.warning(f"[AgentLoop] workspace resolve failed: {e}")
        _ws = None
    if _ws:
        workspace_id = _ws.get("id") or workspace_id
        if mission_id and workspace_id:
            try:
                async with shared_http_client() as client:
                    await client.patch(
                        f"{IDENTITY_SVC}/api/raven/missions/{mission_id}",
                        json={"workspace_id": workspace_id},
                        headers={"X-Internal-Secret": INTERNAL_SECRET},
                        timeout=aiohttp.ClientTimeout(total=5.0),
                    )
            except Exception as e:
                log.warning(f"[AgentLoop] Failed to patch workspace_id to mission {mission_id}: {e}")
        _ws_path = _ws.get("resolved_path") or ""
        if _ws_path:
            full_system += (
                f"\n\n[WORKSPACE CONTEXT]\n"
                f"You are operating inside workspace '{workspace_id}'.\n"
                f"Absolute workspace path on disk: {_ws_path}\n"
                f"Do NOT call WorkspaceCreateRequest; this mission is ALREADY assigned a "
                f"workspace. Use workspace_id '{workspace_id}' in every workspace tool call. "
                f"Write files relative to this path. In file tools, set `relative_path` to the "
                f"file's path RELATIVE to the workspace root (e.g. 'game.py' or 'src/main.py'). "
                f"Do NOT use the `local_path` field (e.g. 'users/default/...') as a file path; "
                f"it is an internal identifier, not a location on disk. Shell commands already "
                f"run inside this workspace directory; pass an empty `cwd` (or '.'), and do NOT "
                f"'cd' into a 'users/...' path."
            )
    else:
        # No workspace was pre-assigned (a project / new-build mission). Inject an
        # explicit note so Raven follows protocol Step 0 and acquires a dedicated
        # workspace via WorkspaceCreateRequest before any file/shell/git operation
        # and never operates in the Default Workspace (reserved for maintenance).
        full_system += (
            "\n\n[WORKSPACE NOTE]\n"
            "No workspace is pre-assigned to this mission. Per protocol Step 0, your VERY "
            "FIRST tool call MUST be WorkspaceCreateRequest to acquire a dedicated workspace "
            "(e.g. {\"@type\": \"WorkspaceCreateRequest\", \"id\": \"raven-<project>\", "
            "\"display_name\": \"...\"}). Capture the returned id and pass it as "
            "`workspace_id` in EVERY following WorkspaceFileWriteRequest / WorkspaceShellRequest "
            "/ WorkspaceSettingsUpdateRequest. Do NOT operate in the Default Workspace; it is "
            "reserved for system maintenance only."
        )

    # The workspace this mission started in (typically the user's flagged default).
    # A NEW repository must never be created here. Raven acquires a dedicated sandbox
    # via WorkspaceCreateRequest; those ids are tracked in `created_workspaces` so the
    # repo-creation guardrail can allow only Raven-created workspaces (fail-closed).
    starting_ws_id = workspace_id
    created_workspaces: set[str] = set()
    # Original workspace id -> fresh id used by this mission. Keeps retries of
    # WorkspaceCreateRequest idempotent without adopting an earlier run's files.
    renamed_workspaces: dict[str, str] = {}

    # 1. Fetch dynamic settings and resolve the provider/model for THIS mission.
    # A mission may opt in to a specific provider (admin-only at creation time).
    # That choice is local to this call: get_provider/settings, and therefore
    # every other caller, stay on the household's active provider.
    settings = await get_dynamic_llm_settings()
    active_provider_name = settings.get("active_llm_provider", "ollama")
    mission_provider_name = await _mission_provider_name(mission_id)
    provider_name = mission_provider_name or active_provider_name
    if mission_provider_name:
        try:
            provider = await get_mission_provider(settings, mission_provider_name)
        except RuntimeError as e:
            # No key / bad provider configuration: fail the mission with the
            # reason (never the key itself) instead of silently falling back to
            # the local model. "SYSTEM ERROR:" marks it failed, not completed.
            error_msg = f"SYSTEM ERROR: {e}"
            log.error(f"[AgentLoop] Mission {mission_id} provider '{mission_provider_name}' unavailable: {e}")
            await stream_event("result_error", error_msg)
            return error_msg
    else:
        provider = await get_provider(settings)

    # Log relevant model settings for debugging
    log.info(f"[AgentLoop] Settings: active_provider={active_provider_name}, "
             f"mission_provider={mission_provider_name or 'default'}, "
             f"assistant_model={settings.get('assistant_model')}, "
             f"coding_model={settings.get('coding_model')}")

    # 2. Resolve Role-Based Model (Coder/Assistant) if selected_model is a generic alias
    original_model = selected_model
    # Role aliases that should resolve to a configured model rather than being
    # treated as an explicit model name. "coding" (the settings key) and synonyms
    # all map to coding_model; assistant/chat map to assistant_model.
    ROLE_ASSISTANT = {"assistant", "chat"}
    ROLE_CODER = {"coder", "coding", "code", "repair", "raven", "dev", "developer", "technical"}
    if selected_model in ROLE_ASSISTANT or selected_model in ROLE_CODER:
        tech_keywords = ["coder", "fix", "repair", "audit", "mission", "raven", "development", "git", "workspace"]
        is_technical = (selected_model in ROLE_CODER) or any(word in query.lower() for word in tech_keywords)

        selected_model = settings.get("coding_model") or "" if is_technical else settings.get("assistant_model") or ""
        log.info(f"[AgentLoop] Model resolved from '{original_model}' to '{selected_model}' (is_technical={is_technical})")
    else:
        log.info(f"[AgentLoop] Using explicit model: '{selected_model}' (not a role alias)")

    # Fail fast if config is missing or invalid
    if not selected_model:
        error_msg = f"No valid model configured for {provider_name}. Please configure it in the UI."
        await stream_event("result_error", error_msg)
        return error_msg

    # P2: Pre-compute VRAM-safe inference params ONCE per mission instead of an
    # HTTP round-trip to the LLM on every iteration and every retry (a 30-60
    # iteration mission with 3 retries each was making ~180 redundant calls).
    # Settings and VRAM posture are stable for the duration of a single mission.
    mission_vram_params = await get_vram_safe_params(selected_model, settings, provider_name)
    log.info(f"[AgentLoop] Cached mission VRAM params: {mission_vram_params}")

    log.info(f"[AgentLoop] Provider: {provider_name} | Model: {selected_model}")

    # 3. Detect model capabilities (thinking/reasoning support) and configure accordingly
    model_name_lower = selected_model.lower()
    is_thinking_capable = any(kw in model_name_lower for kw in ["qwen3", "qwen2.5", "deepseek-r1", "qwq"])
    # A configured harness keeps reasoning on for the main mission inference,
    # regardless of the name heuristic; show_thinking still only controls whether
    # that reasoning is shown. The short plan/summary/reflection calls always
    # force it off (see _mission_phase_options).
    mission_thinks = reff.harness_thinks("raven")

    # 4. Enhance system prompt with current date/time and RAG context
    now = datetime.now().strftime("%A, %B %d, %Y at %I:%M %p %Z")
    # No home hub set up: the device tools are not offered (tool_registry.HUB_TOOLS), as on
    # the single-turn path. Fixed per configuration, so the prompt's start stays the same.
    full_system = hub_tool_prompt(full_system)
    # Where information lives and the tool that fetches it (knowledge_map.py): only a
    # small, routed pre-fetch arrives as Retrieved Context. Fixed per configuration and role.
    from services.gateway.knowledge_map import knowledge_map_for

    static_system = f"{full_system}\n\n{knowledge_map_for('raven', is_admin=bool(getattr(creds, 'is_admin', False)), guide=full_system)}"
    # Everything that can change during (or between) missions lives here, in a
    # pinned user message, not in conversation[0].
    dynamic_parts = [f"Current Date/Time: {now}"]
    if str(selected_model or "").strip():
        dynamic_parts.append(f"Active LLM Model: {str(selected_model).strip()}")
    if str(rag_context or "").strip():
        dynamic_parts.append(f"Retrieved Context:\n{rag_context}")
    if sim_context:
        dynamic_parts.append(sim_context)
    pinned_context = "MISSION CONTEXT (dynamic; keep for the whole mission):\n" + "\n\n".join(dynamic_parts)

    injected_ids = injected_lesson_ids(static_system, pinned_context)
    if mission_id and injected_ids:
        try:
            async with shared_http_client() as client:
                await client.post(
                    f"{RAG_SVC}/rag/lessons/injections",
                    json={
                        "mission_id": str(mission_id),
                        "user_id": str(rag_user or "default"),
                        "lesson_ids": injected_ids,
                    },
                    headers={"X-Internal-Secret": INTERNAL_SECRET},
                    timeout=aiohttp.ClientTimeout(total=5.0),
                )
        except Exception as e:
            log.debug(f"[AgentLoop] Lesson injection accounting skipped: {e}")

    ollama_payload = {
        "model": selected_model,
        "messages": _no_consecutive_user([
            {"role": "system", "content": static_system},
            {"role": "user", "content": pinned_context},
            *short_term,
            {"role": "user", "content": query},
        ]),
        "stream": False,
        "options": {
            "enable_thinking": (is_thinking_capable and show_thinking) or mission_thinks,
            "include_reasoning": (is_thinking_capable and show_thinking) or mission_thinks,
            "show_thinking": show_thinking,
            "temperature": 0.0,
            "reasoning_effort": reff.for_harness("raven"),
            **({"harness": "raven", "capture_thinking": True} if mission_thinks else {}),
        },
    }


    MAX_TOOL_ITERATIONS = 60  # ceiling; overridable per-deployment via the
    # raven_max_iterations dynamic LLM setting. The loop also self-terminates on
    # stagnation (repeated failures) or on a detected action loop, so a higher
    # ceiling is safe: long missions are allowed as long as they keep making
    # distinct progress.
    # Consecutive textual (no-tool-call) responses tolerated before the loop
    # decides the agent is stuck and terminates. Without this, a single plan-as-
    # text reply after the first tool call ends the whole mission prematurely.
    # Lower than the historical 12 so a chatty model fails fast (triggering the
    # worker's same-family retry) instead of yapping until the hard time cap.
    MAX_IDLE_NUDGES = 6
    # Persist the audit log to the mission record every N iterations so
    # long-running missions stay observable even when they never reach the
    # normal completion tail (worker-side gates finalize missions early).
    RAVEN_AUDIT_CHECKPOINT_EVERY = 5
    loop_start = asyncio.get_event_loop().time()
    preempted_total_seconds = 0.0
    #: The value last published to Redis, so the worker only hears real changes.
    preempted_published = 0.0
    exec_data = None
    ans = ""
    successful_tool_calls = 0
    # SIM: a tool error awaiting a successful retry (the correction is the
    # lesson). The third item is the rejected payload, so the recovery can
    # record the concrete argument-key/shape difference.
    _sim_pending_tool_error: tuple[str, str, Any] | None = None
    # Queue of tool calls remaining from a batched inference (a proven command
    # chain). One LLM inference can enqueue many steps; each subsequent turn runs
    # one queued step WITHOUT a new inference, so the whole chain costs a single
    # reasoning cycle instead of one per step.
    pending_batch: list[dict] = []
    generated_plan = ""

    # --- VRAM-SAFE SCRATCHPAD ---
    action_log = []

    # --- HARNESS GUARDS (OpenCode-orchestrator / Hermes patterns) ---
    # These let the runtime (not the model) decide when work is truly done.
    #  * _recent_actions: (signature, succeeded) for stagnation detection.
    #  * _written_files / _verified_files: enforce lint/test before finishing.
    _recent_actions: list[tuple[str, bool]] = []
    # (goal_sig, outcome_sig) for shell runs only; feeds detect_no_progress so
    # exit-0 loops (e.g. a --selftest that crashes before printing GAME_OK) are
    # caught even when the literal command string varies between iterations.
    _recent_shell_runs: list[tuple[str, str]] = []
    _written_files: set[str] = set()
    # Mission discipline: the objectives checklist and the runtime-checked debrief.
    _discipline = Discipline()
    _debrief_answer: str | None = None
    _verified_files: set[str] = set()
    _web_research_calls = 0
    _verification_nudge_sent = False
    _stagnation_nudge_sent = False
    _loop_nudge_sent = False
    # (signature, succeeded, error digest) per tool call, for detect_mission_loop.
    _loop_history: list[tuple[str, bool, str]] = []
    _mission_loop_nudged_at: int | None = None
    _mission_loop_nudged_key: str | None = None
    _shell_loop_nudge_sent = False
    _shell_loop_diversify_sent = False
    _consecutive_no_tool = 0
    # Full text of the most recent model reply, bounded, so the mission record
    # can store the failing reply instead of only the last streamed fragment.
    _last_reply_text = ""
    # Read-only calls already run this mission (normalized signature -> iteration),
    # URLs known dead, and fetched text for citation verification.
    _read_only_signatures: dict[str, int] = {}
    _dead_urls: set[str] = set()
    # dead URL -> the URL as requested, and -> its verified "did you mean" URLs.
    _dead_url_originals: dict[str, str] = {}
    _dead_url_suggestions: dict[str, list[dict]] = {}
    # requested URL -> the working URL an auto-resolved read actually fetched.
    _resolved_urls: dict[str, str] = {}
    _mission_sources: dict[str, str] = {}
    record_mission_source(_mission_sources, query)
    # canonical source key -> first iteration it was fetched, for reuse notes
    _source_fetch_steps: dict[str, int] = {}
    # per-mission external web-host health: stop retrying a host that failed twice
    _host_health = HostHealth()
    _required_items: list[str] = extract_required_items(query)
    # canonical source URL -> persisted .sources/...txt path, for quote messages
    _source_files: dict[str, str] = {}
    # URLs a WebSearch surfaced but the mission has not read: the fallback set a
    # stuck-research redirect points the model at.
    _search_result_urls: list[str] = []
    # Closed research still permits citation-saving fetches: URLs named in a
    # citation-fix message, "did you mean" suggestions, and a small budget of
    # other new URLs.
    _citation_fix_urls: set[str] = set()
    _closed_web_budget = 5
    _research_guard = ResearchPhaseGuard()
    _pending_research_redirect: str | None = None
    _repeat_batch_detected = False
    _citation_holds = 0
    _citation_section_appended = False
    # The most recently written gated report, plus nudge-to-finish state.
    _last_gated_report: str | None = None
    _citation_ok_inspections = 0
    _pending_finish_report: str | None = None
    _salvaged_report: str | None = None
    _completed_cleanly = False
    _budget_exit: str | None = None  # 'time' | 'steps' when the loop exits on a cap
    _salvage_attempted = False  # one bounded end-of-run write attempt
    _deliverable_failed = False  # the deliverable was still missing after salvage
    _gated_doc_exts = set(GATED_DOC_EXTS)
    # Anti-shrink: per-path set of H2 headings whose sections carried verified
    # citations in a previous gate check; a rewrite that drops one must be told
    # to restore it.
    _verified_headings_by_path: dict[str, set[str]] = {}
    # ... and per heading the citation strings that verified it, so a renamed
    # heading still matches its previous section by verified citations.
    _verified_citations_by_path: dict[str, dict[str, frozenset[str]]] = {}

    # --- DELIVERABLE-DRIVEN SECTION SUPPORT --------------------------------
    # The harness does the bookkeeping, not the model: derive one section per
    # numbered question/part (fallback a single "Findings"), write a skeleton
    # deliverable before any research happens, then drive the mission with
    # "N of M sections answered" progress. Pure mission-agnostic helpers live
    # in deliverable_sections.py; nothing here names a specific mission kind.
    _required_deliverable_paths: list[str] = list(required_deliverables(query))
    _required_skeleton_targets: set[str] = {
        str(path).strip()
        for path in _required_deliverable_paths
        if str(path).strip() and str(path).strip() not in _PSEUDO_DELIVERABLE_PATHS
    }
    _deliverable_sections: dict[str, list[str]] = {}
    _deliverable_answered: dict[str, int] = {}
    _deliverable_streams: dict[str, tuple[int, int]] = {}
    _skeleton_written: set[str] = set()
    _escalation_armed = False
    _escalation_research_attempts = 0
    _stall_fingerprint: tuple | None = None
    _stall_count = 0
    _stall_notice_sent: tuple | None = None
    _write_truncated_notice: str | None = None
    # After a reply is cut off mid-write, stay in write-mode (no re-reads, no
    # new research) until one deliverable section is answered.
    _write_mode = False
    _last_write_mode_refusal: str | None = None
    _write_read_history: dict[str, dict] = {}
    # Same-file re-read compaction: an unchanged file returns a short note plus a
    # pointer instead of another full read; a changed file is read normally.
    _workspace_read_cache: dict[str, dict[str, Any]] = {}
    _clone_records: list[repo_clone_sources.CloneRecord] = []

    # --- NAMED EVIDENCE FROM THE BRIEF ------------------------------------
    # The brief names passages, terms, URLs and files it expects the mission to
    # fetch. Track which were fetched so a one-call-per-step model gets a batch
    # nudge, and so first fetches of named items are progress within a cap.
    _named_evidence: list[NamedEvidence] = extract_named_evidence(
        query,
        exclude=(
            list(_required_deliverable_paths) + sorted(_PSEUDO_DELIVERABLE_PATHS)
        ),
    )
    _fetched_evidence_keys: set[str] = set()
    _last_step_first_fetches = 0
    _evidence_nudge: str | None = None
    _evidence_nudge_key: tuple | None = None
    # The stall may arm before any section exists; its first section's named
    # research is allowed through once.
    _first_section_research_allowed = True

    # --- PLANNING PHASE ---
    try:
        raven_plan = hub_tool_prompt(await load_prompt(get_http_client(), PROMPT_RAVEN_PLAN))
        plan_prompt = [
            {"role": "system", "content": raven_plan},
            {"role": "user", "content": f"Mission: {query}\n\nCreate a concise execution plan:"}
        ]
        # Thinking-capable models default to emitting reasoning; a thinking-only
        # reply would strip to an empty plan (the provider only surfaces
        # thinking when show_thinking is requested), so keep the plan phase
        # direct like the summary/reflection phases.
        plan_data = await execute_inference(
            provider,
            selected_model,
            plan_prompt,
            _mission_phase_options(temperature=0.1, num_predict=512, include_reasoning=True),
        )
        generated_plan = plan_data.get("message", {}).get("content", "").strip()
        if generated_plan:
            # A mission that already has a workspace plans against it, never against
            # a second one: the planner rules say so, this check holds a drifted plan
            # to the same line.
            if workspace_id:
                generated_plan = _plan_avoid_duplicate_workspace(generated_plan, workspace_id)
            action_log.append(f"PLAN GENERATED:\n{generated_plan}")
            log.info(f"[AgentLoop] Planning phase complete. Plan:\n{generated_plan[:500]}")
            await stream_event(
                "system",
                f"PLAN GENERATED:\n{generated_plan[:2000]}",
            )
    except BackendUnavailable:
        raise  # the local AI is off: the worker parks the mission until it is back
    except Exception as e:
        log.warning(f"[AgentLoop] Planning phase failed (continuing without plan): {e}")
        generated_plan = ""

    # --- CHECKPOINT/RESUME ---
    start_iteration = 0
    mission_waypoints = []
    if mission_id:
        try:
            r_cp = await _get_redis_cmd()
            cp_raw = await r_cp.get(f"raven:checkpoint:{mission_id}")
            if cp_raw:
                cp = json.loads(cp_raw)
                start_iteration = cp.get("iteration", 0)
                action_log = cp.get("action_log", [])
                exec_data = cp.get("last_exec_data")
                successful_tool_calls = cp.get("successful_tool_calls", 0)
                # Restore adopted workspace + written files so guidance/phase and
                # payload workspace_id survive a resume (see _save_checkpoint).
                _cp_ws = cp.get("workspace_id")
                if _cp_ws:
                    workspace_id = _cp_ws
                _cp_files = cp.get("written_files")
                if isinstance(_cp_files, list):
                    _written_files.update(_cp_files)
                _cp_verified = cp.get("verified_files")
                if isinstance(_cp_verified, list):
                    _verified_files.update(_cp_verified)
                _cp_web = cp.get("web_research_calls")
                if isinstance(_cp_web, int):
                    _web_research_calls = _cp_web
                mission_waypoints = waypoints_from_checkpoint(cp.get("waypoints"))
                _discipline.restore(cp)
                log.info(f"[AgentLoop] Resuming mission {mission_id} from iteration {start_iteration} (restored {len(action_log)} action log entries, {len(mission_waypoints)} waypoints)")
            # NOTE: do NOT close r_cp; it is the module-level shared singleton
            # returned by _get_redis_cmd(). Closing it here would set the
            # connection dead while _redis_cmd still points to it (no None
            # reset), causing all subsequent Redis ops to fail.
        except Exception as e:
            log.warning(f"[AgentLoop] Failed to load checkpoint for mission {mission_id}: {e}")

    # Iteration ceiling: long missions allowed, but bounded and guarded by
    # stagnation/loop detection below. Overridable per-deployment.
    try:
        max_iterations = int(str((settings or {}).get("raven_max_iterations", MAX_TOOL_ITERATIONS)).strip())
    except (ValueError, TypeError):
        max_iterations = MAX_TOOL_ITERATIONS
    if max_iterations < 1:
        max_iterations = MAX_TOOL_ITERATIONS

    # Section-progress stall: count steps with a pending deliverable section
    # and no answered section, regardless of how many new sources arrive. New
    # evidence is not progress; only a section body replaced is. First fetches
    # of items the brief names are the exception, within a bounded allowance.
    _section_stall_steps = section_progress_stall_steps(max_iterations)
    _section_progress_stall = SectionProgressStall(
        _section_stall_steps,
        required_first_fetch_cap=required_first_fetch_cap(
            len(_named_evidence), _section_stall_steps
        ),
    )

    # Runtime hard wall-clock cap for a single mission. Operational config MUST be
    # read from the Config DB (GlobalSetting `raven_max_total_seconds`), NOT from
    # .env/env; the runtime only reads .env during seeding. Falls back to the
    # module default if the setting is absent. Mirrors `raven_max_iterations` above.
    raven_max_total = mission_time_limit(settings)

    _citation_user_context = {
        "user": creds.user,
        "is_admin": creds.is_admin,
        "api_key": creds.api_key,
    }

    async def _persist_mission_query() -> None:
        """Persist the mission prompt so the citation gate can quote it too."""
        if not workspace_id:
            return
        query_text = _mission_sources.get(MISSION_SOURCE_KEY)
        if not query_text:
            return
        try:
            _source_files.update(
                await persist_source_records(
                    workspace_id,
                    [{"source": MISSION_SOURCE_KEY, "text": query_text}],
                    _citation_user_context,
                )
            )
        except Exception as _pq_err:
            log.warning(f"[AgentLoop] Could not persist mission query source: {_pq_err}")

    # Resume/start with an existing workspace: rebuild the in-memory store so
    # the citation gate and SourceQuoteRequest survive a gateway restart.
    if workspace_id:
        try:
            _restored_files = await restore_sources_from_workspace(
                workspace_id, _mission_sources, _citation_user_context
            )
            _source_files.update(_restored_files)
            if _restored_files:
                log.info(
                    f"[AgentLoop] Restored {len(_restored_files)} persisted source(s) "
                    f"from {source_store.INDEX_PATH}"
                )
        except Exception as _restore_err:
            log.warning(f"[AgentLoop] Could not restore persisted sources: {_restore_err}")
        await _persist_mission_query()

    # A source restored from disk was already fetched. Do not let a brief-named
    # item that happens to be cached count as a first fetch (the requirement is
    # that re-reads and already-cached sources still advance the stall clock).
    if _named_evidence:
        _cached_haystack = "\n".join(
            text
            for key, text in _mission_sources.items()
            if key != MISSION_SOURCE_KEY and isinstance(text, str)
        )
        _fetched_evidence_keys.update(
            _evidence_key(text)
            for text in named_evidence_in_text(_named_evidence, _cached_haystack)
        )

    def _persisted_paths_note(text: object, *, limit: int = 5) -> str:
        """Point a citation-fix message at the persisted file for its sources."""
        haystack = str(text or "").lower()
        if not haystack:
            return ""
        hits: list[str] = []
        for key, file_path in _source_files.items():
            if key and key.lower() in haystack and file_path not in hits:
                hits.append(file_path)
            if len(hits) >= limit:
                break
        if not hits:
            return ""
        return (
            " Persisted source file(s): "
            + ", ".join(hits)
            + " (read them with WorkspaceFileReadRequest or quote them with SourceQuoteRequest)."
        )

    def _persisted_sources_note(*, limit: int = 5) -> str:
        """A short list of persisted source files and fetched bible/calibre keys."""
        parts: list[str] = []
        files = list(dict.fromkeys(_source_files.values()))[:limit]
        if files:
            parts.append(
                "Persisted source files: "
                + ", ".join(files)
                + " (SourceQuoteRequest quotes them exactly)."
            )
        bible_calibre = [
            key
            for key in dict.fromkeys((_mission_sources or {}).keys())
            if str(key).lower().startswith(("bible://", "calibre://"))
        ][:limit]
        if bible_calibre:
            parts.append(
                "Fetched citable sources: " + ", ".join(bible_calibre)
            )
        if not parts:
            return ""
        return " " + " ".join(parts)

    def _is_report_only() -> bool:
        """True when this mission's deliverables are documents, not code."""
        try:
            from services.gateway.main import is_report_only_mission as _report_only

            if callable(_report_only):
                return bool(_report_only(query))
        except Exception:
            pass
        docs = GATED_DOC_EXTS
        written = {path for path in _written_files if path}
        if not written:
            return False
        return all(
            (path.rsplit(".", 1)[-1].lower() if "." in path else "") in docs
            for path in written
        )

    def _citations_required() -> bool:
        """True when this mission's reports must carry verified citations."""
        return citations_required(query, _is_report_only())

    def _guidance_deliverable_kind() -> str:
        """Report missions must write a document; code missions ship code."""
        return "report" if required_deliverables(query) or _citations_required() else "code"

    def _gated_report_paths() -> list[str]:
        """Report files in this mission that are subject to the citation gate."""
        return sorted(
            path
            for path in _written_files
            if (path.rsplit(".", 1)[-1].lower() if "." in path else "") in _gated_doc_exts
        )

    def _closed_web_allow_urls() -> set[str]:
        """URLs closed research may still read: suggestions and citation fixes."""
        urls = set(_citation_fix_urls)
        for suggestions in _dead_url_suggestions.values():
            for item in suggestions:
                url = item.get("url") if isinstance(item, dict) else None
                if url:
                    urls.add(str(url))
        return urls

    def _remember_citation_fix_urls(feedback: object) -> None:
        """Learn the exact URLs a citation-fix message tells the model to fetch."""
        if not feedback:
            return
        for url in re.findall(r"https?://[^\s)\]}>,]+", str(feedback)):
            _citation_fix_urls.add(url.rstrip(".,;"))

    async def _read_workspace_text(relative_path: str) -> str | None:
        if not workspace_id:
            return None
        try:
            async with shared_http_client() as client:
                resp = await client.post(
                    f"{WORKSPACE_RUNTIME_SVC}/files/read",
                    json={
                        "workspace_id": workspace_id,
                        "relative_path": relative_path,
                        "max_bytes": MAX_SOURCE_BYTES,
                        "user_context": _citation_user_context,
                    },
                    headers={"X-Internal-Secret": INTERNAL_SECRET},
                    timeout=aiohttp.ClientTimeout(total=15.0),
                )
                if resp.status != 200:
                    return None
                body = await resp.json(content_type=None)
                if isinstance(body, dict) and isinstance(body.get("content"), str):
                    return body["content"]
        except Exception as e:
            log.warning(f"[AgentLoop] Could not read {relative_path} for citation check: {e}")
        return None

    async def _missing_deliverable_names() -> list[str]:
        """Every required document that has not actually been written."""
        return await missing_required_deliverables(
            query,
            _read_workspace_text,
            citations_required=_citations_required(),
            gated_reports=_gated_report_paths(),
            written_files=_written_files,
        )

    async def _missing_deliverable() -> str | None:
        """Name of a required document that has not actually been written.

        A written deliverable that still holds pending sections keeps the
        mission open too: the message names the sections instead of step counts.
        """
        names = await _missing_deliverable_names()
        missing = names[0] if names else None
        if missing:
            action_log.append(
                f"ITERATION {iter_num}: The mission is not complete: {missing} has not been written. "
                "Write it (with citations) before finishing."
            )
            return missing
        pending_hold = await _pending_section_hold()
        if pending_hold:
            action_log.append(f"ITERATION {iter_num}: {pending_hold}")
            return pending_hold
        return None

    async def _remaining_step_work(missing: list[str] | None = None) -> list[str]:
        """Short labels for work still missing, shown with the step countdown.

        Only called once the countdown fires. Required-item matching is left to
        the citation gate's ``verify_required_items`` helper.
        """
        work = list(missing) if missing is not None else await _missing_deliverable_names()
        reports = _gated_report_paths()
        if _required_items and reports:
            listed: set[int] = set()
            for relative_path in reports:
                text = await _read_workspace_text(relative_path)
                if text is None:
                    continue
                problems = verify_required_items(
                    text, required_items_for_file(_required_items, relative_path), _mission_sources
                )
                for problem in problems:
                    if problem.kind != "required_item" or not problem.message.startswith("Not answered: "):
                        continue
                    unanswered = problem.message[len("Not answered: "):]
                    for index, item in enumerate(_required_items, 1):
                        if index in listed or " ".join(item[:200].split()) != unanswered:
                            continue
                        label = " ".join(item.split())
                        if len(label) > 60:
                            label = label[:57].rstrip() + "..."
                        work.append(f"answer question {index} ({label})")
                        listed.add(index)
                        break
        return work

    # --- DELIVERABLE SECTIONS: progress instead of step counts -------------
    def _section_titles(path: str) -> list[str]:
        """Derived section list for one required deliverable (cached).

        Each file derives sections from its own description in the query; a
        single-deliverable mission keeps the whole-query derivation.
        """
        clean = str(path).strip()
        titles = _deliverable_sections.get(clean)
        if titles is None:
            titles = section_titles_for_deliverable(
                query, _required_deliverable_paths, clean
            )
            _deliverable_sections[clean] = titles
        return titles

    async def _deliverable_progress_map() -> dict[str, tuple[int, int, list[str]]]:
        """(total, answered, pending titles) per required deliverable."""
        progress: dict[str, tuple[int, int, list[str]]] = {}
        if not _deliverable_wants_sections():
            return progress
        for path in _required_deliverable_paths:
            path = str(path).strip()
            if not path or path in _PSEUDO_DELIVERABLE_PATHS:
                continue
            text = await _read_workspace_text(path)
            if text is None or not text:
                # A deliverable that is not written yet still owns its sections;
                # progress must count it so no file silently drops out.
                titles = _section_titles(path)
                progress[path] = (len(titles), 0, list(titles))
                continue
            progress[path] = deliverable_progress(text, _section_titles(path))
        return progress

    def _deliverable_wants_sections() -> bool:
        """Deliverable-section scaffolding applies only to report missions."""
        return bool(_guidance_deliverable_kind() == "report")

    def _live_num_predict() -> int:
        """The output limit in effect for this mission (never hardcoded)."""
        try:
            return (
                int(mission_vram_params.get("num_predict", 3072))
                if mission_vram_params
                else 3072
            )
        except (TypeError, ValueError, AttributeError):
            return 3072

    async def _current_section_patch_anchor() -> str | None:
        """Read the current deliverable and build an exact one-section patch."""
        if not (_section_pending_path and _section_pending_titles):
            return None
        skeleton = await _read_workspace_text(_section_pending_path)
        return section_patch_guidance(
            skeleton or "",
            _section_pending_path,
            _section_pending_titles,
            workspace_id,
        )

    async def _with_current_section_patch_anchor(message: str) -> str:
        anchor = await _current_section_patch_anchor()
        return f"{message}\n\n{anchor}" if anchor else message

    async def _cut_off_section_guidance() -> tuple[str | None, str | None, str | None]:
        """Evidence hint, next-step text, and patch anchor for the next section."""
        if not (_section_pending_path and _section_pending_titles):
            return None, None, None
        hint: str | None = None
        patch_anchor: str | None = None
        try:
            skeleton = await _read_workspace_text(_section_pending_path)
            hint = section_evidence_hint(skeleton or "", _section_pending_titles)
            patch_anchor = section_patch_guidance(
                skeleton or "",
                _section_pending_path,
                _section_pending_titles,
                workspace_id,
            )
        except Exception as _hint_e:
            log.warning(f"[AgentLoop] Evidence hint read failed: {_hint_e}")
        step = next_section_step(
            _section_pending_path,
            _section_pending_titles,
            _live_num_predict(),
            evidence_hint=hint,
            patch_anchor=patch_anchor,
        )
        return hint, step, patch_anchor

    async def _write_deliverable_skeleton() -> None:
        """Write each required deliverable's skeleton before research starts.

        One ``## <section>`` per derived numbered question (fallback a single
        ``Findings`` section), each holding the pending marker. The harness
        writes it directly - no model call - and progress is then measured
        from the file on disk.
        """
        if not workspace_id or not _deliverable_wants_sections():
            return
        for path in _required_deliverable_paths:
            path = str(path).strip()
            if not path or path in _PSEUDO_DELIVERABLE_PATHS or path in _skeleton_written:
                continue
            existing = await _read_workspace_text(path)
            if existing is not None and existing.strip():
                _skeleton_written.add(path)  # respect an already-started file
                continue
            titles = _section_titles(path)
            skeleton = render_skeleton(deliverable_title_from_path(path), titles)
            written = await _workspace_write_raw(
                workspace_id, path, skeleton, _citation_user_context
            )
            if not written:
                continue
            _skeleton_written.add(path)
            _written_files.add(path)
            skeleton_note = (
                f"Skeleton deliverable written to {path}: "
                f"{len(titles)} section(s) pending your cited answers. Fill one "
                "section per step with WorkspaceFilePatchRequest - replace that "
                "section's '_Pending' body with the answer (never rewrite the "
                "whole file in one write)."
            )
            action_log.append(f"ITERATION {iter_num}: {skeleton_note}")
            await stream_event("system", skeleton_note)

    def _section_escalation_parts(
        progress: dict[str, tuple[int, int, list[str]]],
    ) -> tuple[str, list[str]]:
        """(first deliverable with pending sections, pending titles) for the gate."""
        return first_pending_section(_required_deliverable_paths, progress)

    async def _pending_section_hold() -> str | None:
        """Hold message while a written deliverable still has pending sections."""
        if not _deliverable_wants_sections():
            return None
        for path, (total, answered, pending) in (await _deliverable_progress_map()).items():
            if pending:
                return (
                    f"The mission is not complete: {path} still has pending sections "
                    f"({answered} of {total} answered): {', '.join(pending)}. "
                    "Replace each pending section's '_Pending' body with your cited "
                    "answer (WorkspaceFilePatchRequest, one section per write)."
                )
        return None

    async def _append_citation_section(relative_path: str, problems: list) -> bool:
        """Salvage the report: replace invented quotes, then note what is left."""
        text = await _read_workspace_text(relative_path)
        if text is None or not workspace_id:
            return False
        updated = salvage_report(text, problems, _mission_sources)
        if updated == text:
            return False
        try:
            async with shared_http_client() as client:
                resp = await client.post(
                    f"{WORKSPACE_RUNTIME_SVC}/files/write",
                    json={
                        "workspace_id": workspace_id,
                        "relative_path": relative_path,
                        "content": updated,
                        "create_parents": True,
                        "user_context": _citation_user_context,
                    },
                    headers={"X-Internal-Secret": INTERNAL_SECRET},
                    timeout=aiohttp.ClientTimeout(total=30.0),
                )
                if resp.status == 200:
                    action_log.append(
                        f"ITERATION {iter_num}: salvaged {relative_path} "
                        f"({len(problems)} unsupported claim(s) reported; invented quotes replaced)."
                    )
                    return True
                log.warning(f"[AgentLoop] Could not append citations section to {relative_path}: HTTP {resp.status}")
        except Exception as e:
            log.warning(f"[AgentLoop] Could not append citations section to {relative_path}: {e}")
        return False

    async def _citation_gate(
        stopping: bool = False,
    ) -> tuple[bool, bool, list, str | None]:
        """The one citation decision every completion path must use.

        Reads every gated report, verifies it against the fetched sources, and
        returns ``(may_complete, unverified, problems, report_path)``.

        * Citations OK: may_complete=True, unverified=False.
        * Problems and hold budget left: may_complete=False; the caller must keep
          working (or, for a completion phrase, ``continue`` the loop).
        * Holds exhausted, or ``stopping=True`` (idle/loop/iteration-cap): the
          remaining problems are appended as ``## Unverified citations`` and the
          mission may complete with unverified=True.

        A gated report only becomes a "verified artifact" here, never through a
        cat/wc/grep inspection.
        """
        nonlocal _citation_holds, _citation_section_appended, _salvaged_report, _verified_headings_by_path, _verified_citations_by_path

        if not workspace_id or not _citations_required():
            return True, False, [], None
        reports = _gated_report_paths()
        problems_by_report: dict[str, list] = {}
        for relative_path in reports:
            text = await _read_workspace_text(relative_path)
            if text is None:
                continue
            problems = verify_citations(
                text,
                _mission_sources,
                require_citations=True,
                required_items=required_items_for_file(_required_items, relative_path),
            )
            if problems:
                problems_by_report[relative_path] = problems
            else:
                _verified_files.add(relative_path)
        # Anti-shrink: for every gated report path, check whether a rewrite
        # dropped a section that previously carried a verified citation.
        for relative_path in reports:
            text = await _read_workspace_text(relative_path)
            if text is None:
                continue
            dropped = dropped_verified_sections(
                _verified_headings_by_path.get(relative_path, set()),
                text,
                previous_citations=_verified_citations_by_path.get(relative_path),
            )
            if dropped:
                if relative_path not in problems_by_report:
                    # The report is clean but lost a verified section; create
                    # an entry and remove it from _verified_files if it was clean.
                    _verified_files.discard(relative_path)
                    problems_by_report[relative_path] = []
                problems_by_report[relative_path].append(
                    CitationProblem(
                        "dropped_section",
                        (
                            f"Section(s) that had verified citations were removed; restore them: "
                            f"{', '.join(sorted(dropped))}"
                        ),
                        "Restore these sections with their citations.",
                    )
                )
            # Union current verified-section headings for the next check; never reset.
            _verified_headings_by_path[relative_path] = (
                _verified_headings_by_path.get(relative_path, set())
                | verified_section_headings(text, _mission_sources)
            )
            _verified_citations_by_path[relative_path] = merge_verified_citations(
                _verified_citations_by_path.get(relative_path, {}),
                verified_sections_with_citations(text, _mission_sources),
            )
        if not problems_by_report:
            # A clean gate supersedes any earlier salvage decision; otherwise a
            # stale flag would suppress the final summarization phase.
            _salvaged_report = None
            return True, False, [], None

        all_problems = [
            problem for problems in problems_by_report.values() for problem in problems
        ]
        for problem in all_problems:
            _remember_citation_fix_urls(getattr(problem, "fix", ""))
        if not stopping:
            _citation_holds += 1
        gate = citation_gate(all_problems, _citation_holds, stopping=stopping)
        if not gate.may_complete:
            for relative_path, problems in problems_by_report.items():
                for problem in problems:
                    log.warning(f"[AgentLoop] CITATION {relative_path}: {problem}")

            listed = 0
            for relative_path, problems in problems_by_report.items():
                for problem in problems:
                    if listed >= 10:
                        break
                    action_log.append(
                        f"CITATION {relative_path}: {problem}"
                        f"{_persisted_paths_note(str(problem))}"
                    )
                    listed += 1
            _github_involved = "github.com" in (query or "").lower() or "raw.githubusercontent.com" in (query or "").lower()
            if not _github_involved:
                _github_involved = any(
                    "github.com" in str(k).lower() or "raw.githubusercontent.com" in str(k).lower()
                    for k in (_mission_sources or {})
                )
            if _github_involved:
                _citation_hint = (
                    "Do not claim completion. Fetch https://raw.githubusercontent.com/<owner>/<repo>/<ref>/<path> "
                    "and cite exact lines, or remove the claim."
                )
            else:
                _citation_hint = (
                    "Do not claim completion. Fetch and cite your verified sources "
                    "(URLs, workspace files, bible:// or calibre:// sources), or remove unsupported claims."
                )
            action_log.append(
                f"ITERATION {iter_num}: CITATION CHECK FAILED ({len(all_problems)} unsupported claim(s)). "
                f"{_citation_hint}"
                f"{_persisted_sources_note()}"
            )
            return False, False, all_problems, None

        if not _citation_section_appended:
            for relative_path, problems in problems_by_report.items():
                await _append_citation_section(relative_path, problems)
            _citation_section_appended = True
        report_path = (
            _last_gated_report
            if _last_gated_report in problems_by_report
            else next(iter(problems_by_report))
        )
        _salvaged_report = report_path
        log.warning(
            f"[AgentLoop] Completing with {len(all_problems)} unverified citation(s) in "
            f"{report_path}; appended '{UNVERIFIED_CITATIONS_HEADING}'."
        )
        return True, gate.unverified, all_problems, report_path

    async def _verify_written_report(relative_path: str) -> list:
        """Verify a freshly written gated report against fetched sources."""
        nonlocal _verified_headings_by_path, _verified_citations_by_path
        if not workspace_id:
            return []
        text = await _read_workspace_text(relative_path)
        if text is None:
            return []
        problems = verify_citations(
            text,
            _mission_sources,
            require_citations=True,
            required_items=required_items_for_file(_required_items, relative_path),
        )
        for problem in problems:
            log.warning(f"[AgentLoop] CITATION {relative_path}: {problem}")
        if not problems:
            log.info(f"[AgentLoop] CITATIONS OK for {relative_path}")
        # Anti-shrink: dropped verified sections are appended to the problem list.
        dropped = dropped_verified_sections(
            _verified_headings_by_path.get(relative_path, set()),
            text,
            previous_citations=_verified_citations_by_path.get(relative_path),
        )
        for heading in sorted(dropped):
            problems.append(
                CitationProblem(
                    "dropped_section",
                    f"Section that had verified citations was removed; restore it: {heading}",
                    "Restore this section with its citations.",
                )
            )
        # Union current verified-section headings for the next check; never reset.
        _verified_headings_by_path[relative_path] = (
            _verified_headings_by_path.get(relative_path, set())
            | verified_section_headings(text, _mission_sources)
        )
        _verified_citations_by_path[relative_path] = merge_verified_citations(
            _verified_citations_by_path.get(relative_path, {}),
            verified_sections_with_citations(text, _mission_sources),
        )
        return problems

    def _observe_research_turn(calls: list[dict], results: list[object]) -> None:
        """Count a turn's web-call outcomes and escalate when research stalls.

        Only web calls count. A turn where no call produced new successful content
        (a repeat, a dead page, an error, or a search surfacing only already-seen
        URLs) is a stall; any real new content resets the streak. At two stalls
        the model is redirected to unread URLs; at four, web research is closed.
        """
        nonlocal _pending_research_redirect
        web_results = [
            result
            for call, result in zip(calls, results, strict=False)
            if _normalized_action(call) in _REPEATABLE_WEB_ACTIONS
        ]
        if not web_results:
            return
        stuck = _research_guard.observe(web_results)
        if stuck == RESEARCH_STUCK_NUDGE_AFTER:
            unread = unread_research_urls(
                _search_result_urls, _mission_sources, _dead_urls
            )
            dead_view = {
                _dead_url_originals.get(key, key): _dead_url_suggestions.get(key, [])
                for key in sorted(_dead_urls)
            }
            message = build_research_redirect_message(dead_view, unread, turns=stuck)
            action_log.append(f"RESEARCH REDIRECT:\n{message}")
            _pending_research_redirect = message
        if _research_guard.closed and stuck >= RESEARCH_CLOSED_AFTER:
            action_log.append(
                f"RESEARCH CLOSED: {RESEARCH_CLOSED_MESSAGE}. Workspace reads, "
                "workspace writes and shell remain allowed."
                f"{_persisted_sources_note()}"
            )


    def _write_mode_reason() -> str:
        """Why write mode is on, for truthful logs and notices."""
        if _write_truncated_notice:
            return "cut-off write"
        if _section_progress_stall.armed:
            return "section-progress stall"
        if _escalation_armed:
            return "write-now point"
        return "write mode"


    async def _allow_first_section_research(call: object) -> str | None:
        """Let one research fetch that names the pending first section through.

        The section-progress stall can arm before any section exists; the first
        section then needs the fetch its own heading names.  Consume the
        one-shot allowance only when the fetch is actually allowed.
        """
        nonlocal _first_section_research_allowed
        if not (
            _first_section_research_allowed
            and _section_progress_stall.armed
            and not any(_deliverable_answered.values())
        ):
            return None
        if not isinstance(call, dict):
            return None
        notice = first_section_research_notice(
            _normalized_action(call),
            _call_payload(call),
            pending_sections=_section_pending_titles,
            reason=_write_mode_reason(),
            num_predict=_live_num_predict(),
        )
        if not notice:
            return None
        _first_section_research_allowed = False
        log.info(
            f"[AgentLoop] First-section research allowed once at "
            f"iteration {iter_num}/{max_iterations}: {notice}"
        )
        action_log.append(f"ITERATION {iter_num}: {notice}")
        await stream_event("system", f"ITERATION {iter_num}: {notice}")
        return notice


    def _note_named_evidence_fetch(
        action_name: object, payload: object, result: object = None
    ) -> list[str]:
        """Mark brief-named items this successful call fetched, first time only."""
        nonlocal _last_step_first_fetches
        if not _named_evidence:
            return []
        if not _is_read_only_call({"action": str(action_name or "")}):
            return []
        if isinstance(result, dict):
            status = str(result.get("status") or "").upper()
            if status and status not in ("SUCCESS", "OK", "PARTIAL"):
                return []
        haystack = json.dumps(payload or {}, ensure_ascii=False, default=str)
        remaining = remaining_named_evidence(
            _named_evidence, _fetched_evidence_keys
        )
        newly = named_evidence_in_text(remaining, haystack)
        for text in newly:
            _fetched_evidence_keys.add(_evidence_key(text))
        if newly:
            _last_step_first_fetches += len(newly)
        return newly


    def _maybe_evidence_nudge(
        template_call: object,
        fetched: list[str],
        *,
        returned_calls: int,
    ) -> None:
        """Nudge a one-call-per-step model to batch the remaining named items."""
        nonlocal _evidence_nudge, _evidence_nudge_key
        if returned_calls != 1 or not fetched:
            return
        fetched_key = _evidence_key(fetched[0])
        kind = next(
            (
                item.kind
                for item in _named_evidence
                if _evidence_key(item.text) == fetched_key
            ),
            None,
        )
        remaining = remaining_named_evidence(
            _named_evidence, _fetched_evidence_keys
        )
        if kind:
            same_kind = [item for item in remaining if item.kind == kind]
            if len(same_kind) >= 2:
                remaining = same_kind
        if len(remaining) < 2:
            return
        key = (
            str((template_call or {}).get("action") or ""),
            tuple(sorted(_evidence_key(item.text) for item in remaining)),
        )
        if key == _evidence_nudge_key:
            return
        nudge = evidence_batch_nudge(template_call, fetched[0], remaining)
        if not nudge:
            return
        _evidence_nudge = nudge
        _evidence_nudge_key = key
        action_log.append(
            f"BATCH NUDGE: {len(remaining)} named item(s) remain; fetch them "
            "together in one reply."
        )


    def _section_digest(path: str, section: str) -> str | None:
        """Cached-source excerpts the pending section or deliverable references."""
        if not _mission_sources or not section:
            return None
        # The stored mission query is not a fetched source; it would match every
        # term the brief names and crowd out the real excerpts.
        cached_sources = {
            key: text
            for key, text in _mission_sources.items()
            if key != MISSION_SOURCE_KEY
        }
        if not cached_sources:
            return None
        required = (
            required_items_for_file(_required_items, path) if path else []
        )
        if path:
            description = deliverable_descriptions(
                query, _required_deliverable_paths
            ).get(str(path).strip(), "")
            if description:
                required = [*required, description]
        return section_guidance_digest(
            section,
            required,
            cached_sources,
            source_files=_source_files,
            exclude=_required_deliverable_paths,
        )


    async def _compress_context() -> tuple[str, str]:
        """Compress action_log into a summary + recent entries to prevent context bloat.

        When action_log exceeds COMPRESS_THRESHOLD chars, older entries are summarized
        into a compact header that also carries the fetched-sources ledger. Only the
        most recent entries are kept in full.

        Returns: (compressed_summary, recent_entries_joined)
        """
        summary, recent_joined = compress_action_log(
            action_log,
            sources=_mission_sources,
            source_files=_source_files,
        )
        if not summary:
            return "", recent_joined
        kept = min(CONTEXT_KEEP_RECENT, len(action_log))
        log.info(
            f"[AgentLoop] Context compressed: {len(action_log) - kept} older entries summarized, "
            f"{kept} recent kept"
        )
        return summary, recent_joined

    async def _create_mission_waypoint(iter_num: int, reason: str) -> None:
        """Best-effort workspace waypoint snapshot (git ref) + in-memory record."""
        nonlocal mission_waypoints
        if not workspace_id:
            return
        revision = None
        try:
            async with shared_http_client() as client:
                resp = await client.post(
                    f"{WORKSPACE_RUNTIME_SVC}/git/waypoint/create",
                    json={
                        "workspace_id": workspace_id,
                        "name": f"mission-{mission_id or 'adhoc'}-iter-{iter_num}",
                        "reason": reason,
                        "user_context": _citation_user_context,
                    },
                    headers={"X-Internal-Secret": INTERNAL_SECRET},
                    timeout=aiohttp.ClientTimeout(total=15.0),
                )
                if resp.status == 200:
                    data = await resp.json()
                    revision = ((data.get("waypoint") or {}).get("head_sha")
                                or (data.get("waypoint") or {}).get("ref"))
        except Exception as e:
            log.debug(f"[AgentLoop] Waypoint git snapshot skipped for iter {iter_num}: {e}")
        wp, mission_waypoints = _create_waypoint_record(
            mission_waypoints,
            iteration=iter_num,
            reason=reason,
            workspace_revision=revision,
            created_at=asyncio.get_event_loop().time(),
            metadata={"workspace_id": workspace_id},
        )
        log.info(f"[AgentLoop] Waypoint {wp.id} recorded at iter {iter_num} (rev={revision!r})")

    async def _rollback_mission_waypoint(*, waypoint_id: str | None = None, before_iteration: int | None = None) -> dict:
        """Rollback workspace to a recorded waypoint. Best-effort, returns status dict."""
        target = select_rollback_target(mission_waypoints, waypoint_id=waypoint_id, before_iteration=before_iteration)
        if not target:
            return {"status": "NO_WAYPOINT", "message": "No waypoint available for rollback"}
        if not workspace_id:
            return {"status": "NO_WORKSPACE", "message": "No workspace to roll back"}
        if not target.workspace_revision and not target.metadata.get("workspace_id"):
            return {"status": "NO_REVISION", "message": f"Waypoint {target.id} has no workspace revision"}
        try:
            async with shared_http_client() as client:
                resp = await client.post(
                    f"{WORKSPACE_RUNTIME_SVC}/git/waypoint/rollback",
                    json={
                        "workspace_id": workspace_id,
                        "name": f"mission-{mission_id or 'adhoc'}-iter-{target.iteration}",
                        "user_context": _citation_user_context,
                    },
                    headers={"X-Internal-Secret": INTERNAL_SECRET},
                    timeout=aiohttp.ClientTimeout(total=30.0),
                )
                body = await resp.json() if resp.content_type == "application/json" else {"detail": await resp.text()}
                if resp.status != 200:
                    return {"status": "ERROR", "message": body.get("detail") or f"Rollback failed ({resp.status})", "waypoint": target.to_dict()}
                return {"status": "SUCCESS", "waypoint": target.to_dict(), "result": body}
        except Exception as e:
            return {"status": "ERROR", "message": str(e), "waypoint": target.to_dict()}

    async def _save_checkpoint(iter_num: int) -> None:
        if not mission_id:
            return
        try:
            # Create a git waypoint snapshot at coarse intervals (best-effort).
            if workspace_id and (iter_num == 1 or iter_num % 5 == 0):
                await _create_mission_waypoint(iter_num, reason=f"checkpoint-iter-{iter_num}")
            r_cp = await _get_redis_cmd()
            cp_data = {
                "iteration": iter_num,
                "action_log": action_log[-20:],
                "last_exec_data": exec_data,
                "successful_tool_calls": successful_tool_calls,
                # Persist the adopted workspace + files-written so a RESUMED mission
                # keeps its build phase. Without this, workspace_id reset to None on
                # resume and the adaptive guidance wrongly reported the 'create_ws'
                # phase forever (never giving batch/budget guidance), and blank
                # workspace_id could leak into payloads.
                "workspace_id": workspace_id,
                "written_files": sorted(_written_files),
                "verified_files": sorted(_verified_files),
                "web_research_calls": _web_research_calls,
                "waypoints": waypoints_to_checkpoint(mission_waypoints),
                **_discipline.to_checkpoint(),
                "updated_at": asyncio.get_event_loop().time(),
            }
            await r_cp.setex(
                f"raven:checkpoint:{mission_id}",
                (raven_max_total if raven_max_total != float("inf") else RAVEN_MAX_TOTAL_SECONDS) + 60,
                json.dumps(cp_data),
            )
            # NOTE: do NOT close r_cp: shared singleton; see checkpoint-load comment.
        except Exception as e:
            log.warning(f"[AgentLoop] Failed to save checkpoint at iter {iter_num}: {e}")

    async def _clear_checkpoint() -> None:
        if not mission_id:
            return
        try:
            r_cp = await _get_redis_cmd()
            await r_cp.delete(f"raven:checkpoint:{mission_id}")
            # NOTE: do NOT close r_cp: shared singleton; see checkpoint-load comment.
        except Exception as e:
            log.warning(f"[AgentLoop] Failed to clear checkpoint for mission {mission_id}: {e}")

    async def _persist_audit_checkpoint() -> None:
        """Persist the current audit log to the mission record.

        Called periodically during long missions so the output_log stays
        observable even if the loop never reaches the normal completion tail
        (e.g. worker-side gates that finalize the mission early).
        """
        if not mission_id or not full_audit_log:
            return
        try:
            summarized_log = normalize_audit_log(full_audit_log)
            last_llm_reply = last_llm_reply_text(_last_reply_text, full_audit_log)
            patch_body = {"output_log": json.dumps(summarized_log)}
            if last_llm_reply is not None:
                patch_body["last_llm_reply"] = last_llm_reply
            async with shared_http_client() as client:
                await client.patch(
                    f"{IDENTITY_SVC}/api/raven/missions/{mission_id}",
                    json=patch_body,
                    headers={"X-Internal-Secret": INTERNAL_SECRET},
                    timeout=aiohttp.ClientTimeout(total=10.0),
                )
            log.info(f"[AgentLoop] Persisted output_log checkpoint ({len(summarized_log)} events)")
        except Exception as e:
            log.warning(f"[AgentLoop] Failed to persist output_log checkpoint for mission {mission_id}: {e}")
        finally:
            # The workspace event file is flushed even when the PATCH above
            # fails: a check-in that only propagated to Redis but never wrote
            # the .raven/events shard once ended the mission's event log
            # mid-flight (iterations after ~50 went missing).
            try:
                await events.flush_to_workspace(workspace_id, _citation_user_context)
            except Exception as _flush_e:
                log.warning(f"[AgentLoop] Failed to flush mission event file at checkpoint: {_flush_e}")

    # Reconstruct history if resuming/refining from output_log or history_log
    prior_conversation_turns = []
    if mission_id:
        try:
            output_log_raw = history_log
            if not output_log_raw:
                async with shared_http_client() as ws_client:
                    resp = await ws_client.get(
                        f"{IDENTITY_SVC}/api/raven/missions/{mission_id}",
                        headers={"X-Internal-Secret": INTERNAL_SECRET},
                        timeout=aiohttp.ClientTimeout(total=5.0),
                    )
                    if resp.status == 200:
                        m_data = await resp.json()
                        output_log_raw = m_data.get("output_log")

            if output_log_raw and isinstance(output_log_raw, str):
                try:
                    audit_events = json.loads(output_log_raw)
                except Exception:
                    audit_events = []
                if audit_events:
                    log.info(f"[AgentLoop] Found existing output_log with {len(audit_events)} events for mission {mission_id}. Reconstructing history.")

                    current_tool = None
                    current_payload = None

                    for ev in audit_events:
                        ev_type = ev.get("raw_type") or ev.get("type")
                        ev_data = ev.get("raw_data") or ev.get("data")

                        if ev_type == "action":
                            current_tool = str(ev_data).replace("Executing Tool: ", "").strip()
                        elif ev_type == "action_payload":
                            payload_val = ev.get("payload") or ev_data
                            try:
                                current_payload = json.loads(payload_val) if isinstance(payload_val, str) else payload_val
                            except Exception:
                                current_payload = payload_val
                        elif ev_type in ("result_success", "result_error"):
                            tool_name = ev.get("tool") or current_tool
                            if tool_name:
                                # The normalized audit log carries the tool payload
                                # on the *result* event (action_payload events are
                                # dropped during summarization). Prefer it so the
                                # reconstructed "previous tool call" round-trips with
                                # its real arguments instead of `null`, which would
                                # otherwise teach the model to emit `payload: null`.
                                _pv = ev.get("payload")
                                if isinstance(_pv, str):
                                    try:
                                        _pv = json.loads(_pv)
                                    except Exception:
                                        _pv = current_payload
                                elif _pv is None:
                                    _pv = current_payload
                                if not isinstance(_pv, dict):
                                    _pv = current_payload if isinstance(current_payload, dict) else {}
                                tool_json = {"action": tool_name, "payload": _pv}
                                prior_conversation_turns.append({"role": "assistant", "content": json.dumps(tool_json)})
                                prior_conversation_turns.append({"role": "user", "content": f"LAST TOOL RESULT:\n{ev_data}"})
                                # Also reconstruct action_log step
                                step_num = len(action_log) + 1
                                action_log.append(f"Step {step_num}: {tool_name} -> {str(ev_data)[:200]}")
                            current_tool = None
                            current_payload = None

                    # Cap reconstructed history to the last 20 tool/result pairs (40 turns)
                    if len(prior_conversation_turns) > 40:
                        prior_conversation_turns = prior_conversation_turns[-40:]
                    # Cap action_log too
                    if len(action_log) > 20:
                        action_log = action_log[-20:]
        except Exception as e:
            log.warning(f"[AgentLoop] Failed to reconstruct mission history: {e}")

    # Persistent, compacted conversation history. This lets the model retain learned
    # context (decisions, constraints, prior tool results) across a long mission
    # instead of only ever seeing the single most-recent tool result each turn.
    conversation: list[dict] = [
        {"role": "system", "content": static_system},
        {"role": "user", "content": (
            f"MISSION LOCK: {query}"
            + (f"\n\nEXECUTION PLAN:\n{generated_plan}" if generated_plan else "")
            + f"\n\n{pinned_context}"
        )},
    ]
    if prior_conversation_turns:
        conversation.extend(prior_conversation_turns)
    conversation = _no_consecutive_user(conversation)

    iter_num = start_iteration

    for agent_iter in range(start_iteration, max_iterations):
        iter_num = agent_iter + 1
        iter_start = asyncio.get_event_loop().time()

        # --- HARD TIMEOUT CHECK ---
        elapsed_total = max(0.0, iter_start - loop_start - preempted_total_seconds)
        if elapsed_total > raven_max_total:
            log.error(f"[AgentLoop] HARD TIMEOUT after {elapsed_total:.0f}s at iteration {iter_num}")
            # Surface what actually got done. The raw `ans` may hold an internal
            # batch-continuation placeholder ("[batch] <tool>") or be empty, which
            # is useless to the user, so compose a meaningful partial result from the
            # action log and any verified workspace artifacts instead.
            _partial_result = compose_timeout_partial_result(
                successful_tool_calls, action_log, _written_files, _verified_files
            )
            ans = (
                f"ERROR: Raven job exceeded time limit of {raven_max_total}s. "
                f"Partial result: {_partial_result}"
            )
            _budget_exit = "time"
            await _clear_checkpoint()
            break

        # --- HARD KILL SWITCH (Redis pub/sub) ---
        if mission_id:
            try:
                if await _is_kill_flag_set(mission_id):
                    log.warning(f"[AgentLoop] MISSION KILL SIGNAL RECEIVED for {mission_id}. Terminating.")
                    await stream_event("system", "Mission terminated by user.")
                    await _clear_checkpoint()
                    return "MISSION TERMINATED: User requested cancellation via control plane."
            except Exception as e:
                log.error(f"[AgentLoop] Error checking mission kill flag: {e}")

        # --- PAUSE FOR LLM ACCESS (Redis pub/sub; replaces 5s poll loop) ---
        if mission_id:
            try:
                _pause_started = asyncio.get_event_loop().time()
                killed_while_paused = await _await_mission_resume(mission_id, stream_event, preempted_total_seconds)
                preempted_total_seconds += max(0.0, asyncio.get_event_loop().time() - _pause_started)
                if preempted_total_seconds > preempted_published:
                    preempted_published = preempted_total_seconds
                    await _publish_preempted_seconds(mission_id, preempted_total_seconds)
                if killed_while_paused:
                    await _clear_checkpoint()
                    return "MISSION TERMINATED: User requested cancellation via control plane."
            except Exception as e:
                log.error(f"[AgentLoop] Error in mission pause/resume handling: {e}")

        # --- LIVE STEER: drain any queued user guidance at iteration start ---
        _drained_guidance: list = []
        if mission_id:
            try:
                _drained_guidance = await _drain_mission_steer(mission_id)
                for _entry in _drained_guidance:
                    try:
                        await stream_event("user_guidance", f"Guidance from {_entry.get('user', 'unknown')}: {_entry.get('message', '')}")
                    except Exception as _se:
                        log.warning(f"[AgentLoop] Failed to emit user_guidance event: {_se}")
            except Exception as _de:
                log.warning(f"[AgentLoop] Steer drain failed: {_de}")

        # --- DELIVERABLE SKELETON (harness-written, no model call) ---
        # Report missions with a required deliverable file get their section
        # skeleton BEFORE any research happens: one ## block per derived
        # numbered question (fallback one Findings section), each holding the
        # pending marker. Progress is then measured from the file on disk.
        if (
            agent_iter < 3
            and not _required_skeleton_targets.issubset(_skeleton_written)
        ):
            try:
                await _write_deliverable_skeleton()
            except Exception as _skel_e:
                log.warning(f"[AgentLoop] Skeleton deliverable step failed: {_skel_e}")

        # Batched command-chain continuation
        # If a previous inference returned an array of tool calls (a proven
        # command chain), the remainder lives in `pending_batch`. Execute the next
        # queued step WITHOUT a new LLM inference; the whole chain is driven by a
        # single reasoning cycle instead of one per step.
        skip_inference, tool_data = _next_batch_step(pending_batch)
        _guidance_branch = "batch_continuation" if skip_inference else "unknown"
        if skip_inference:
            log.info(f"[AgentLoop] Batch continuation: executing queued tool {tool_data.get('action')!r} ({len(pending_batch)} remaining)")

        await stream_event("system", f"Agent loop iteration {iter_num}/{max_iterations} started.")
        log.info(f"[AgentLoop] Iteration {iter_num}/{max_iterations} | total elapsed {elapsed_total:.0f}s")

        if iter_num % RAVEN_AUDIT_CHECKPOINT_EVERY == 0:
            await _persist_audit_checkpoint()
        elif events._file_bytes >= RAVEN_EVENT_FLUSH_BYTES:
            # Between checkpoints a large pending event buffer is written out
            # anyway: a mission that crashed past the next checkpoint once lost
            # every iteration after the last shard.
            await events.flush_to_workspace(workspace_id, _citation_user_context)

        heartbeat_stop = asyncio.Event()

        async def _heartbeat(iter_n: int, t0: float, heartbeat_stop: asyncio.Event = heartbeat_stop) -> None:
            while not heartbeat_stop.is_set():
                try:
                    await asyncio.wait_for(heartbeat_stop.wait(), timeout=RAVEN_HEARTBEAT_INTERVAL)
                    break
                except TimeoutError:
                    pass
                elapsed = asyncio.get_event_loop().time() - t0
                if elapsed > RAVEN_HUNG_THRESHOLD:
                    log.warning(f"[AgentLoop] ⚠ HUNG WARNING: iter {iter_n} waiting {elapsed:.0f}s for Ollama")
                else:
                    log.info(f"[AgentLoop] ♥ heartbeat: iter {iter_n} | waiting for Ollama {elapsed:.0f}s")

        hb_task = asyncio.create_task(_heartbeat(agent_iter + 1, iter_start))

        try:
            # Compress action-log context to prevent token bloat
            ctx_summary, ctx_recent = await _compress_context()

            user_content = ""
            if ctx_summary:
                user_content += ctx_summary + "\n\n"
            user_content += "RECENT ACTIONS:\n" + ctx_recent
            if exec_data:
                # Keep tool output large enough that the model can actually SEE full
                # test failures / tracebacks; that is the whole point of a big context. The
                # old 500/2000-char caps hid the exact pytest error lines the model
                # needed to fix, which caused endless "run tests -> can't see the
                # failure -> guess -> re-run" loops. Bounded, but generous.
                _PER_FIELD_CAP = 6000
                _TOTAL_CAP = 12000
                safe_exec_data = exec_data.copy() if isinstance(exec_data, dict) else {"result": str(exec_data)}
                if "detail" in safe_exec_data and isinstance(safe_exec_data["detail"], dict):
                    for key in ["content", "stdout", "stderr"]:
                        val = safe_exec_data["detail"].get(key)
                        if val and len(str(val)) > _PER_FIELD_CAP:
                            # Keep the TAIL: pytest prints the failing assertions and
                            # the short summary at the END, which is what we need.
                            s = str(val)
                            safe_exec_data["detail"][key] = (
                                "...[TRUNCATED HEAD]...\n" + s[-_PER_FIELD_CAP:]
                            )
                    # When the detail contains batch results, give every member
                    # a fair share of the total cap so no page is silently cut off.
                    safe_exec_data["detail"] = _cap_batch_members(
                        safe_exec_data["detail"], _TOTAL_CAP,
                    )

                # Sanitize credentials from execution results before feeding to LLM
                safe_exec_data = sanitize_for_llm(safe_exec_data)

                # Strip full_content/truncated so the model only sees the capped
                # slice; the full bytes live in the workspace for citations.
                safe_exec_data = strip_full_content(safe_exec_data)

                # Hard limit on total exec_data size (bounded, but large enough for
                # a full traceback).
                exec_json = json.dumps(safe_exec_data)
                if len(exec_json) > _TOTAL_CAP:
                    exec_json = exec_json[:_TOTAL_CAP] + "\n...[TRUNCATED FOR CONTEXT WINDOW]..."

                user_content += f"\n\nLAST TOOL RESULT:\n{exec_json}"
            # PIPELINE-DRIVEN ADAPTIVE GUIDANCE: steer the LLM toward the efficient
            # next move based on live mission state (phase, last failure, budget,
            # repetition) instead of a single static instruction. This is what
            # makes long autonomous builds converge inside the time budget.
            try:
                _last_status = (exec_data.get("status") if isinstance(exec_data, dict) else None)
            except Exception:
                _last_status = None
            _elapsed_frac = (elapsed_total / raven_max_total) if raven_max_total else 0.0
            _repeating = detect_no_progress(_recent_shell_runs, window=NO_PROGRESS_WINDOW)
            _repeating = _repeating or _repeat_batch_detected
            _repeat_batch_detected = False
            # Count down whichever budget is about to run out: steps or clock.
            # Compute what is still missing only once the notice will fire, to
            # keep earlier turns cheap. Use the same values as _elapsed_frac.
            _seconds_left = (
                max(0.0, raven_max_total - elapsed_total)
                if math.isfinite(raven_max_total)
                else None
            )
            _seconds_total = raven_max_total if math.isfinite(raven_max_total) else None
            _step_notice: str | None = None
            _missing_documents: list[str] = []
            if (
                max_iterations - iter_num <= _step_budget_threshold(max_iterations)
                or _time_budget_low(_seconds_left, _seconds_total)
            ):
                _missing_documents = await _missing_deliverable_names()
                _step_notice = step_budget_notice(
                    iter_num,
                    max_iterations,
                    await _remaining_step_work(_missing_documents),
                    seconds_left=_seconds_left,
                    seconds_total=_seconds_total,
                    missing_deliverables=_missing_documents,
                )
                if _step_notice:
                    action_log.append(f"ITERATION {iter_num}: {_step_notice}")
            # Hard deadline: past 85% of either budget only writing the
            # missing deliverable is allowed (see the gate below).
            _gate_due = _deliverable_deadline_due(
                iter_num, max_iterations, _seconds_left, _seconds_total
            )
            _gate_missing = _missing_documents if _gate_due else []

            # --- Deliverable progress, not step counts, drives the mission ---
            # "N of M sections answered" is read from the deliverable on disk;
            # the escalation and the stall rule key off section fills.
            _progress_notice: str | None = None
            _section_pending_path = ""
            _section_pending_titles: list[str] = []
            if _deliverable_wants_sections() and workspace_id:
                try:
                    _progress = await _deliverable_progress_map()
                except Exception as _prog_e:
                    log.warning(f"[AgentLoop] Deliverable progress read failed: {_prog_e}")
                    _progress = {}
                _answers_now = 0
                for path, (_total, answered, _pending) in _progress.items():
                    _answers_now += answered
                    prior = _deliverable_answered.get(path)
                    if prior is not None and answered > prior:
                        _escalation_armed = False  # a section got filled
                        _escalation_research_attempts = 0
                        _write_truncated_notice = None  # a fill write landed
                    _write_mode = write_mode_after_progress(_write_mode, prior, answered)
                    _deliverable_answered[path] = answered
                _section_pending_path, _section_pending_titles = first_pending_section(
                    _required_deliverable_paths, _progress
                )
                if _section_pending_path:
                    _total_all = sum(t for t, _a, _p in _progress.values())
                    _answered_all = sum(_a for _t, _a, _p in _progress.values())
                    _progress_notice = progress_notice(
                        _section_pending_path,
                        _total_all,
                        _answered_all,
                        _section_pending_titles,
                        file_count=len(_progress),
                        max_chars=section_write_max_chars(_live_num_predict()),
                    )
                    _pending_section_title = (
                        _section_pending_titles[0]
                        if _section_pending_titles
                        else ""
                    )
                    _digest_text = _section_digest(
                        _section_pending_path, _pending_section_title
                    )
                    if _digest_text:
                        _progress_notice = f"{_progress_notice}\n\n{_digest_text}"
                    _stream_key = (_section_pending_path, _total_all, _answered_all)
                    if _deliverable_streams.get(_section_pending_path) != (_total_all, _answered_all):
                        _deliverable_streams[_section_pending_path] = (_total_all, _answered_all)
                        await stream_event(
                            "sections",
                            {"total": _total_all, "answered": _answered_all},
                        )
                        await _persist_sections_state(_total_all, _answered_all)
                    # Write-now point: arm the section escalation each turn
                    # while sections are still pending (disarmed by a fill).
                    if _deliverable_budget_due(
                        iter_num, max_iterations, _seconds_left, _seconds_total
                    ):
                        _escalation_armed = True
                    # Stall rule: K consecutive steps with no new source and
                    # no section filled => fill pending sections with what is
                    # known, gaps marked honestly.
                    _stall_fp = (
                        len(_mission_sources),
                        _answers_now,
                        len(_written_files),
                    )
                    if _stall_fp == _stall_fingerprint:
                        _stall_count += 1
                    else:
                        _stall_count = 0
                        _stall_notice_sent = None
                    _stall_fingerprint = _stall_fp
                    if (
                        _stall_count >= deliverable_stall_steps()
                        and _stall_notice_sent != _stall_fp
                    ):
                        _stall_notice_sent = _stall_fp
                        _escalation_armed = True
                        _stall_text = stall_notice(
                            _section_pending_path, _section_pending_titles
                        )
                        _progress_notice = (
                            f"{_progress_notice}\n\n{_stall_text}"
                            if _progress_notice
                            else _stall_text
                        )
                    # Section-progress stall: a mission that keeps adding new
                    # sources but never answers a section is still stalled.
                    # Counted independently of the source fingerprint above, so
                    # new web/Bible results cannot reset it; cached re-reads
                    # add nothing and therefore also count as no progress. A
                    # step that first-fetched brief-named items is exempt,
                    # within the stall's own cap.
                    _section_stall_tripped = _section_progress_stall.observe(
                        _answers_now,
                        pending=True,
                        required_first_fetch=_last_step_first_fetches > 0,
                    )
                    _last_step_first_fetches = 0
                    if _section_stall_tripped:
                        _first_section = (
                            _section_pending_titles[0]
                            if _section_pending_titles
                            else "the next section"
                        )
                        log.info(
                            f"[AgentLoop] Section-progress stall: "
                            f"{_section_progress_stall.steps} steps without an "
                            f"answered section; steering to "
                            f"{_section_pending_path}#{_first_section}"
                        )
                    if _section_progress_stall.armed:
                        # Arm the same escalation the write-now point uses, and
                        # reuse write-mode so new external research and full
                        # re-reads of already-read files are refused until a
                        # section body is replaced.
                        _escalation_armed = True
                        _write_mode = True
                        _section_stall_text = section_progress_stall_notice(
                            _section_pending_path,
                            _section_pending_titles,
                            _live_num_predict(),
                            patch_anchor=await _current_section_patch_anchor(),
                        )
                        _progress_notice = (
                            f"{_progress_notice}\n\n{_section_stall_text}"
                            if _progress_notice
                            else _section_stall_text
                        )
                    log.info(
                        f"[AgentLoop] Deliverable progress: {_answered_all}/{_total_all} "
                        f"sections answered across {len(_progress)} files "
                        f"(next: {_section_pending_path})"
                    )
                else:
                    # Nothing pending: the section clock is idle.
                    _section_progress_stall.observe(_answers_now, pending=False)
                if _write_truncated_notice:
                    _progress_notice = (
                        f"{_write_truncated_notice}\n\n{_progress_notice}"
                        if _progress_notice
                        else _write_truncated_notice
                    )
            # The previous step's first-fetch count is consumed by the stall
            # observation above; never let it leak into an idle mission.
            _last_step_first_fetches = 0
            _guidance = build_adaptive_guidance(
                workspace_id=workspace_id,
                files_written=len(_written_files),
                last_status=_last_status,
                elapsed_frac=_elapsed_frac,
                repeating=_repeating,
                web_research_calls=_web_research_calls,
                research_closed=_research_guard.closed,
                deliverable_kind=_guidance_deliverable_kind(),
                step_notice=_step_notice,
                deliverable_progress_notice=_progress_notice,
            )
            _guidance_branch = guidance_branch(
                workspace_id=workspace_id,
                last_status=_last_status,
                elapsed_frac=_elapsed_frac,
                repeating=_repeating,
                research_closed=_research_guard.closed,
            )
            if _pending_research_redirect:
                # One-shot, but action_log also keeps it for the compressed history.
                user_content += "\n\n" + _pending_research_redirect
                _pending_research_redirect = None
            if _guidance:
                user_content += "\n\n" + _guidance
            if _evidence_nudge:
                user_content += "\n\n" + _evidence_nudge
                _evidence_nudge = None
            _objectives_line = _discipline.line()
            if _objectives_line:
                user_content += "\n\n" + _objectives_line
            if _drained_guidance:
                user_content += "\n\n" + _format_user_guidance(_drained_guidance)

            # Maintain a running, compacted conversation so the model retains learned
            # context across the mission instead of only seeing the last tool result.
            # Chat templates reject two consecutive `user` messages. On a
            # pending-batch continuation the previous turn can already be a
            # user observation, so merge rather than append a second one.
            if conversation and conversation[-1].get("role") == "user":
                conversation[-1] = {
                    **conversation[-1],
                    "content": f"{conversation[-1].get('content', '')}\n\n{user_content}",
                }
            else:
                conversation.append({"role": "user", "content": user_content})
            conversation = _compact_conversation(conversation, mission_vram_params)
            ollama_payload["messages"] = _no_consecutive_user(conversation)

            # --- FUEL EVENT: record token budget per iteration ---
            fuel_tokens = _conversation_token_budget(conversation)
            num_ctx_val = int(mission_vram_params.get("num_ctx", 16384)) if mission_vram_params else 16384
            num_predict_val = int(mission_vram_params.get("num_predict", 3072)) if mission_vram_params else 3072
            fuel_budget = num_ctx_val - num_predict_val - 1024
            await stream_event("fuel", {"fuel_used": fuel_tokens, "fuel_budget": fuel_budget})

            # --- RETRY LOGIC ---
            MAX_INFERENCE_RETRIES = 3
            # Raven missions wait up to 30 minutes for a free GPU slot before
            # giving up; this budget is separate from MAX_INFERENCE_RETRIES.
            SLOT_BUSY_BUDGET = 30 * 60

            # Outer while-loop waits for a free slot. SlotBusyError does NOT
            # consume any of the MAX_INFERENCE_RETRIES below.
            slot_busy_budget_start = asyncio.get_event_loop().time()
            while True:
                # Check kill flag on every wait cycle so a user cancel takes
                # effect even while we're blocked on a busy GPU.
                if mission_id:
                    try:
                        if await _is_kill_flag_set(mission_id):
                            heartbeat_stop.set()
                            await hb_task
                            log.warning(f"[AgentLoop] Mission {mission_id} terminated by user during slot wait.")
                            await stream_event("system", "Mission terminated by user.")
                            await _clear_checkpoint()
                            return "MISSION TERMINATED: User requested cancellation via control plane."
                    except Exception as e:
                        log.error(f"[AgentLoop] Error checking mission kill flag: {e}")

                # Hard budget: if the GPU stayed busy for 30 minutes, fail the
                # mission with a clear message instead of looping forever.
                if asyncio.get_event_loop().time() - slot_busy_budget_start >= SLOT_BUSY_BUDGET:
                    heartbeat_stop.set()
                    await hb_task
                    await stream_event("system", "MISSION FAILED: local GPU stayed busy for 30 minutes")
                    await _clear_checkpoint()
                    return "MISSION FAILED: local GPU stayed busy for 30 minutes"

                try:
                    retry_count = 0
                    while retry_count < MAX_INFERENCE_RETRIES:
                        try:
                            # Stick to the requested model for all attempts
                            model_to_use = selected_model
                            # P2: reuse the per-mission cached VRAM params (computed once
                            # above) rather than re-querying the LLM every retry.
                            vram_params = mission_vram_params
                            # Autonomous missions get the deepest thinking budget; keep
                            # the level constant for every turn to preserve the prefix.
# capture_thinking routes hidden reasoning into
                            # chunk_logger -> .raven/events; it is never put
                            # into the conversation history.
                            ollama_payload["options"] = mission_inference_options(
                                vram_params,
                                mission_thinks=mission_thinks,
                                show_thinking=show_thinking,
                            )
                            log.info(f"[AgentLoop] Inference options: {ollama_payload['options']}")
                            log.info(f"[AgentLoop] Executing inference (Attempt {retry_count + 1}/{MAX_INFERENCE_RETRIES}) for {model_to_use}")

                            async def chunk_logger(chunk: Any):
                                """Stream a token that just arrived from the provider.

                                The provider's callback is annotated as taking ``str`` but
                                streams content parts (``{"type": "thinking"|"content",
                                "text": ...}``); ``stream_event`` flattens them. The
                                annotation here says ``Any`` so the next reader is not
                                told a shape the callers do not honour.
                                """
                                await stream_event("reasoning", chunk)

                            inference_options = ollama_payload.get("options", {})
                            if not isinstance(inference_options, dict):
                                inference_options = {}
                            if skip_inference:
                                # Continue a batched command chain: the next step is already
                                # dequeued into `tool_data`. No new LLM inference is performed.
                                data = {"message": {"content": f"[batch] {tool_data.get('action')}"}}
                            else:
                                data = await asyncio.wait_for(
                                    execute_inference_with_kill(
                                        provider,
                                        selected_model,
                                        cast(list, ollama_payload["messages"]),
                                        inference_options,
                                        mission_id=mission_id,
                                        chunk_callback=chunk_logger,
                                    ),
                                    timeout=RAVEN_HUNG_INFERENCE_TIMEOUT_S,
                                )

                            # Handle thinking-capable models: some models put their entire response
                            # in the thinking/reasoning block when content is empty.
                            msg = data.get("message", {})
                            # Content wins outright: reasoning may only stand in
                            # when the model produced no answer at all, and it is
                            # never written into the conversation as the answer.
                            ans = (msg.get("content") or "").strip()
                            if not ans:
                                ans = (msg.get("thinking") or msg.get("reasoning") or "").strip()
                            # Provider stop reason: Ollama/llama-server report
                            # ``done_reason: "length"`` when num_predict cut the
                            # reply off; OpenAI-compatible providers use
                            # ``finish_reason``. Pass it to the extractors so a
                            # write can never be executed from a cut-off reply.
                            _done_reason = str(
                                data.get("done_reason")
                                or data.get("stop_reason")
                                or data.get("finish_reason")
                                or getattr(provider, "last_done_reason", None)
                                or getattr(provider, "last_finish_reason", None)
                                or ""
                            ).strip()
                            if not ans:
                                log.warning(f"[AgentLoop] Empty output from model on attempt {retry_count + 1}; treating as failure.")
                                raise Exception("Empty model output")
                            break  # Success!
                        except MissionKilledError:
                            raise  # Never retry a user-requested cancel
                        except BackendUnavailable:
                            raise  # the machine is off: retrying in 5 and 10 s cannot help
                        except SlotBusyError:
                            raise  # propagate to outer while-loop; does NOT consume a retry
                        except TimeoutError as e:
                            log.warning(
                                f"[AgentLoop] Inference hung (>{RAVEN_HUNG_INFERENCE_TIMEOUT_S}s) on attempt {retry_count + 1}/{MAX_INFERENCE_RETRIES}: {e!r}"
                            )
                            with contextlib.suppress(Exception):
                                await stream_event(
                                    "system",
                                    f"Inference hung after {RAVEN_HUNG_INFERENCE_TIMEOUT_S}s; cancelled and retrying "
                                    f"(attempt {retry_count + 1}/{MAX_INFERENCE_RETRIES}).",
                                )
                            if retry_count < MAX_INFERENCE_RETRIES - 1:
                                wait_time = 5 * (retry_count + 1)
                                log.info(f"[AgentLoop] Retrying hung inference in {wait_time}s...")
                                await asyncio.sleep(wait_time)
                                retry_count += 1
                                continue
                            raise
                        except Exception as e:
                            if _is_capacity_busy_error(e):
                                raise SlotBusyError(str(e)) from e
                            if _is_preempted_provider_error(e) and mission_id:
                                log.info(
                                    f"[AgentLoop] Inference preempted for mission {mission_id} on attempt {retry_count + 1}; waiting for resume."
                                )
                                cleared, waited = await _wait_for_preemption_clear(
                                    mission_id,
                                    stream_event,
                                    RAVEN_PREEMPTION_WAIT_CAP_SECONDS,
                                    preempted_total_seconds,
                                )
                                preempted_total_seconds += waited
                                if preempted_total_seconds > preempted_published:
                                    preempted_published = preempted_total_seconds
                                    await _publish_preempted_seconds(mission_id, preempted_total_seconds)
                                if not cleared:
                                    try:
                                        if await _is_kill_flag_set(mission_id):
                                            heartbeat_stop.set()
                                            await hb_task
                                            await _clear_checkpoint()
                                            return "MISSION TERMINATED: User requested cancellation via control plane."
                                    except Exception:
                                        pass
                                    log.warning(
                                        f"[AgentLoop] Mission {mission_id} preempted for {waited:.0f}s (cap {RAVEN_PREEMPTION_WAIT_CAP_SECONDS}s); pausing cleanly."
                                    )
                                    await stream_event(
                                        "system",
                                        f"Mission paused: household preemption exceeded {int(RAVEN_PREEMPTION_WAIT_CAP_SECONDS)}s wait cap.",
                                    )
                                    heartbeat_stop.set()
                                    await hb_task
                                    await _clear_checkpoint()
                                    return (
                                        "MISSION PAUSED: Preempted by higher-priority household requests for "
                                        f"longer than {int(RAVEN_PREEMPTION_WAIT_CAP_SECONDS)}s; paused cleanly."
                                    )
                                continue
                            error_str = str(e)
                            # Overflow recovery: if context exceeded, do NOT retry identical
                            # messages. Compact hard (to 50% of budget) and retry once.
                            if _is_context_overflow_error(error_str) and retry_count == 0:
                                log.warning(
                                    f"[AgentLoop] Context overflow detected on attempt 1: {error_str[:200]}. "
                                    "Hard-compacting conversation and retrying once."
                                )
                                # Hard compact: keep only the most recent turns within 50% of
                                # budget. MISSION LOCK + the active plan is pinned and ALWAYS
                                # survives; the static system message stays byte-identical.
                                conversation = _hard_compact_conversation(conversation, query, fuel_budget)
                                ollama_payload["messages"] = conversation
                                # Record the hard-compact fuel event
                                fuel_tokens = _conversation_token_budget(conversation)
                                await stream_event("fuel", {"fuel_used": fuel_tokens, "fuel_budget": fuel_budget, "compacted": True})
                                # Retry once with compacted context
                                wait_time = 5
                                log.info(f"[AgentLoop] Retrying after hard-compact in {wait_time}s...")
                                await asyncio.sleep(wait_time)
                                retry_count += 1
                                continue
                            log.warning(f"[AgentLoop] Inference attempt {retry_count + 1} failed: {e}")
                            if retry_count < MAX_INFERENCE_RETRIES - 1:
                                # If this was an overflow error, do NOT retry again (already retried once)
                                if _is_context_overflow_error(error_str) and retry_count >= 1:
                                    log.error(
                                        "[AgentLoop] Context overflow persists after hard-compact retry. "
                                        "Ending mission."
                                    )
                                    await stream_event("system", "MISSION FAILED: Context window exceeded even after compaction. The mission was too complex for the available context.")
                                    heartbeat_stop.set()
                                    await hb_task
                                    await _clear_checkpoint()
                                    return "MISSION FAILED: Context window exceeded. The mission requirements exceeded the model's context capacity."
                                wait_time = 5 * (retry_count + 1)
                                log.info(f"[AgentLoop] Retrying in {wait_time}s...")
                                await asyncio.sleep(wait_time)
                                retry_count += 1
                                continue
                            else:
                                raise e  # Re-raise on final failure
                    break  # inference succeeded - exit the outer while-loop
                except SlotBusyError:
                    # GPU is still busy; wait a beat and re-poll the slot without
                    # consuming any of the MAX_INFERENCE_RETRIES.
                    log.warning("[AgentLoop] GPU busy (another local job holds the slot); still waiting...")
                    await stream_event("system", "GPU busy: another local job holds the slot; still waiting...")
                    await asyncio.sleep(5)
                    # loop back to top of while and re-check kill + budget

            heartbeat_stop.set()
            await hb_task
            log.info(f"[AgentLoop] Inference completed in {(asyncio.get_event_loop().time() - iter_start)*1000:.0f}ms, iter {agent_iter + 1}")
            log.info(f"[AgentLoop] Response content: {ans[:200]}...")
            # Structural preview: the first non-whitespace char reveals whether the
            # model returned an object ('{') or a batch array ('['). Honest signal
            # for diagnosing batching without dumping full (huge) file content.
            _stripped = ans.lstrip()
            _shape = _stripped[:1] if _stripped else ""
            log.info(
                f"[AgentLoop] Reply shape: first_char={_shape!r} "
                f"len={len(ans)} has_json_array={'[' in ans[:50]}"
            )
            # Keep the whole reply (bounded) for last_llm_reply: the streamed
            # reasoning events are flushed in batches, so their last event is
            # only the tail of this reply.
            if ans:
                _last_reply_text = ans[:LAST_LLM_REPLY_MAX_CHARS]
            # Record this turn so the model retains context in subsequent iterations.
            if ans and ans.strip() and not skip_inference:
                conversation.append({"role": "assistant", "content": ans})
        except MissionKilledError:
            heartbeat_stop.set()
            await hb_task
            log.warning(f"[AgentLoop] Mission {mission_id} terminated by user during iter {agent_iter + 1}.")
            await stream_event("system", "Mission terminated by user.")
            await _clear_checkpoint()
            return "MISSION TERMINATED: User requested cancellation via control plane."
        except BackendUnavailable:
            # Not a failure of the mission: the local AI is offline. The checkpoint
            # is kept so the worker can park the mission and resume it from here.
            heartbeat_stop.set()
            await hb_task
            await stream_event("system", local_ai.MISSION_WAITING)
            raise
        except Exception as e:
            heartbeat_stop.set()
            await hb_task
            log.error(f"[AgentLoop] FATAL: All inference retries failed on iter {agent_iter + 1}: {e}")
            await _clear_checkpoint()
            return f"SYSTEM ERROR: Inference failed after multiple retries. Detail: {e}. Please check the LLM provider status."
        finally:
            # Killing a mission cancels its task (CancelledError skips the
            # handlers above), which left this heartbeat running for good.
            heartbeat_stop.set()
            hb_task.cancel()
            # The reply's last streamed tokens, if no other event followed them.
            with contextlib.suppress(Exception):
                await _flush_reasoning()

        _extraction_meta: dict = {}
        if skip_inference:
            # tool_data was already dequeued from pending_batch at iteration start;
            # it is the next step of an in-flight proven-command chain.
            _done_reason = ""
        else:
            # A single inference may return a *batch* of tool calls (a proven command
            # chain assembled from memory/history). Execute the first immediately and
            # queue the rest; the whole chain runs from THIS one inference instead of
            # burning a reasoning cycle per step.
            batch = extract_action_batch(
                ans, meta=_extraction_meta, stop_reason=_done_reason
            )
            if _extraction_meta.get("truncated_write") or _extraction_meta.get("truncated_action"):
                _cut_off_chars = int(
                    _extraction_meta.get("truncated_chars") or len(ans)
                )
                if _extraction_meta.get("truncated_write"):
                    _cut_off_correction = _truncated_write_correction(_cut_off_chars)
                else:
                    _cut_off_correction = _truncated_action_correction(_cut_off_chars)
                if _extraction_meta.get("truncated_write"):
                    # Steer to the exact next pending section inside the live
                    # output budget instead of the old generic "smaller step".
                    _cut_off_hint, _cut_off_next_step, _cut_off_patch_anchor = (
                        await _cut_off_section_guidance()
                    )
                    if _cut_off_next_step:
                        _write_mode = True
                        _cut_off_correction = cut_off_section_correction(
                            _cut_off_chars,
                            _section_pending_path,
                            _section_pending_titles,
                            _live_num_predict(),
                            evidence_hint=_cut_off_hint,
                            patch_anchor=_cut_off_patch_anchor,
                        )
                    # Show the explicit "your write was cut off" line in the
                    # NEXT notice until a successful deliverable write lands.
                    _write_truncated_notice = truncated_write_notice(
                        _section_pending_path, next_step=_cut_off_next_step
                    )
                log.warning(
                    "[AgentLoop] Refusing a mutating call recovered from a cut-off "
                    f"reply ({_cut_off_chars} chars); steering to one named section "
                    "within the output budget."
                )
                action_log.append(f"ITERATION {iter_num}: {_cut_off_correction}")
                _extraction_meta["_correction_logged"] = True
            # Hard-deadline gate: past 85% of either budget, with a required
            # deliverable still missing, only a write creating that deliverable
            # is executed; anything else (reads, shells, patches of other
            # files) is refused here, before the batch members fan out.
            _gate_call = batch[0] if batch else None
            # If the section-progress stall armed before any section existed,
            # let the first section's own named research through exactly once,
            # then enforce write mode for everything after it.  The helper is
            # called again for a single-object reply, which is not a batch.
            _first_section_fetch_notice = await _allow_first_section_research(
                _gate_call
            )
            if _gate_due and _gate_missing and _gate_call is not None:
                _gate_refusal = deliverable_deadline_gate(
                    deadline_due=True,
                    missing_deliverables=_gate_missing,
                    action_name=_normalized_action(_gate_call),
                    payload=_call_payload(_gate_call),
                )
                if _gate_refusal:
                    log.warning(
                        f"[AgentLoop] Deliverable hard deadline: refusing {_normalized_action(_gate_call)!r} "
                        f"at iteration {iter_num}/{max_iterations}: {_gate_refusal}"
                    )
                    pending_batch.clear()
                    action_log.append(f"ITERATION {iter_num}: {_gate_refusal}")
                    await _record_internal_call(
                        _normalized_action(_gate_call) or "unknown",
                        _call_payload(_gate_call),
                        {"status": "REFUSED", "message": _gate_refusal},
                        events,
                        stream_event,
                    )
                    await stream_event("system", f"ITERATION {iter_num}: {_gate_refusal}")
                    continue
            # Section escalation: past the write-now point with pending
            # sections (or past the hard deadline with the file written but
            # still pending), research is refused until a section gets filled.
            if (
                _gate_call is not None
                and not _first_section_fetch_notice
                and not (_gate_due and _gate_missing)
                and (_escalation_armed or (_gate_due and _section_pending_titles))
            ):
                    _gate_normalized = _normalized_action(_gate_call)
                    if (
                        _escalation_armed
                        and not _gate_due
                        and _gate_normalized in _RESEARCH_BLOCK_ACTIONS
                        and not (
                            _gate_normalized == "workspaceshellrequest"
                            and _is_verification_or_delivery_shell(_call_payload(_gate_call))
                        )
                    ):
                        _escalation_research_attempts += 1
                    _gate_refusal = deliverable_write_too_large(
                        _gate_normalized,
                        _call_payload(_gate_call),
                        _section_pending_path,
                    ) or deliverable_writing_gate(
                        escalate=True,
                        deadline_due=_gate_due,
                        pending_sections=_section_pending_titles,
                        deliverable_path=_section_pending_path,
                        action_name=_gate_normalized,
                        payload=_call_payload(_gate_call),
                        research_refusal_due=(
                            _escalation_research_attempts % 2 == 0
                        ),
                        deliverable_paths=_required_deliverable_paths,
                    )
                    if _gate_refusal:
                        _gate_refusal = await _with_current_section_patch_anchor(
                            _gate_refusal
                        )
                        _gate_digest = _section_digest(
                            _section_pending_path,
                            _section_pending_titles[0]
                            if _section_pending_titles
                            else "",
                        )
                        if _gate_digest:
                            _gate_refusal = f"{_gate_refusal}\n\n{_gate_digest}"
                        log.warning(
                            f"[AgentLoop] Deliverable sections gate: refusing "
                            f"{_normalized_action(_gate_call)!r} at iteration "
                            f"{iter_num}/{max_iterations}: {_gate_refusal}"
                        )
                        pending_batch.clear()
                        action_log.append(f"ITERATION {iter_num}: {_gate_refusal}")
                        await _record_internal_call(
                            _normalized_action(_gate_call) or "unknown",
                            _call_payload(_gate_call),
                            {"status": "REFUSED", "message": _gate_refusal},
                            events,
                            stream_event,
                        )
                        await stream_event("system", f"ITERATION {iter_num}: {_gate_refusal}")
                        continue
            # Write-mode: until one section is answered, re-reading an
            # already-read file and new external research are refused so the
            # next reply writes the named section instead.
            if (
                _write_mode
                and _gate_call is not None
                and not _first_section_fetch_notice
            ):
                _wm_action = _normalized_action(_gate_call)
                _wm_payload = _call_payload(_gate_call)
                _wm_reason = _write_mode_reason()
                _wm_patch_anchor = await _current_section_patch_anchor()
                _wm_deliverable_read = bool(
                    _wm_patch_anchor
                ) and is_write_mode_deliverable_read(
                    _wm_action, _wm_payload, _section_pending_path
                )
                _wm_refusal = write_mode_refusal(
                    _wm_action,
                    _wm_payload,
                    _write_read_history,
                    deliverable_path=_section_pending_path,
                    pending_sections=_section_pending_titles,
                    num_predict=_live_num_predict(),
                    patch_anchor=_wm_patch_anchor,
                    previous_refusal=_last_write_mode_refusal,
                    write_mode_reason=_wm_reason,
                )
                if _wm_refusal:
                    _wm_digest = _section_digest(
                        _section_pending_path,
                        _section_pending_titles[0]
                        if _section_pending_titles
                        else "",
                    )
                    if _wm_digest:
                        _wm_refusal = f"{_wm_refusal}\n\n{_wm_digest}"
                    _last_write_mode_refusal = (
                        None if _wm_deliverable_read else _wm_refusal
                    )
                    log.warning(
                        f"[AgentLoop] Write-mode ({_wm_reason}): "
                        f"{'answering' if _wm_deliverable_read else 'refusing'} "
                        f"{_wm_action!r} at iteration "
                        f"{iter_num}/{max_iterations}: {_wm_refusal}"
                    )
                    pending_batch.clear()
                    action_log.append(f"ITERATION {iter_num}: {_wm_refusal}")
                    await _record_internal_call(
                        _wm_action or "unknown",
                        _wm_payload,
                        {
                            "status": "OK" if _wm_deliverable_read else "REFUSED",
                            "message": _wm_refusal,
                        },
                        events,
                        stream_event,
                    )
                    await stream_event("system", f"ITERATION {iter_num}: {_wm_refusal}")
                    continue
                _last_write_mode_refusal = None
            if batch:
                # Parallel read-only batch: when the model asks for two or more
                # consecutive read-only calls (reads/searches/git status/logs),
                # run them concurrently and collapse them into ONE observation
                # turn. Mutating calls stay strictly sequential.
                _ro_group = []
                for _call in batch:
                    if _is_read_only_call(_call):
                        _ro_group.append(_call)
                    else:
                        break
                if len(_ro_group) >= 2:
                    _ro_ctx = {
                        "user": creds.user,
                        "is_admin": creds.is_admin,
                        "identified_by": getattr(creds, "identified_by", None),
                        "via": "assistant",
                        "voice_satellite": getattr(creds, "voice_satellite", None),
                        # The household zone spoken wall-clock times mean (execution timer.py).
                        "timezone": _household_zone_name(),
                        "api_key": creds.api_key,
                        "ha_url": creds.ha_url,
                        "ha_token": creds.ha_token,
                        "nextcloud_url": getattr(creds, "nextcloud_url", None),
                        "nextcloud_user": getattr(creds, "nextcloud_user", None),
                        "nextcloud_token": getattr(creds, "nextcloud_token", None),
                        "nextcloud_pass": getattr(creds, "nextcloud_pass", None),
                        "github_token": getattr(creds, "github_token", None),
                        "gitlab_token": getattr(creds, "gitlab_token", None),
                        "git_token": getattr(creds, "git_token", None),
                        "audiobookshelf_url": getattr(creds, "audiobookshelf_url", None),
                        "audiobookshelf_user": getattr(creds, "audiobookshelf_user", None),
                        "audiobookshelf_pass": getattr(creds, "audiobookshelf_pass", None),
                        "audiobookshelf_api_key": getattr(creds, "audiobookshelf_api_key", None),
                        "mass_url": getattr(creds, "mass_url", None),
                        "mass_token": getattr(creds, "mass_token", None),
                        "mass_server": getattr(creds, "mass_server", None),
                        "mass_user_id": getattr(creds, "mass_user_id", None),
                        "mass_error": getattr(creds, "mass_error", None),
                    }
                    # Every member of a parallel batch gets the same action/
                    # action_payload stream events a sequential call would emit.
                    await announce_read_only_batch(_ro_group, stream_event)
                    _ro_combined = await _execute_read_only_group(
                        _ro_group,
                        user_context=_ro_ctx,
                        workspace_id=workspace_id,
                        iteration=iter_num,
                        executed_signatures=_read_only_signatures,
                        dead_urls=_dead_urls,
                        research_closed=_research_guard.closed,
                        allow_urls=_closed_web_allow_urls(),
                        allow_new_url_budget=_closed_web_budget,
                        resolved_urls=_resolved_urls,
                        sources=_mission_sources,
                        source_files=_source_files,
                        source_steps=_source_fetch_steps,
                        host_health=_host_health,
                    )
                    exec_data = _ro_combined
                    _closed_web_budget -= int(
                        ((_ro_combined.get("detail") or {}).get("allow_budget_used")) or 0
                    )
                    _closed_web_budget = max(0, _closed_web_budget)
                    _ro_results = (_ro_combined.get("detail") or {}).get(_BATCH_RESULTS_KEY) or []
                    # Compact unchanged same-file re-reads before they enter context:
                    # a changed file keeps the real read, an unchanged one gets a short
                    # "unchanged since step N" note plus the content pointer.
                    for _ri, (_rcall, _rres) in enumerate(zip(_ro_group, _ro_results, strict=False)):
                        if _normalized_action(_rcall) == "workspacefilereadrequest":
                            _ro_results[_ri] = _compact_unchanged_workspace_read(
                                _rres, _workspace_read_cache, iter_num,
                            )
                    _ro_successes = [r for r in _ro_results if not is_tool_failure(r)]
                    successful_tool_calls += len(_ro_successes)
                    if _ro_combined.get("all_repeated"):
                        _repeat_batch_detected = True
                        action_log.append(
                            f"ITERATION {iter_num}: all {len(_ro_group)} read-only calls in this batch "
                            "were already executed earlier. Do not repeat them; use the earlier results."
                        )
                    _persist_records: list[dict] = []
                    _member_persist: list[list[dict]] = []
                    for _ro_act_call, _ro_res in zip(_ro_group, _ro_results, strict=False):
                        _act = _normalized_action(_ro_act_call)
                        _ro_payload = (
                            _ro_act_call.get("payload")
                            if isinstance(_ro_act_call.get("payload"), dict)
                            else _ro_act_call
                        )
                        _member_records: list[dict] = []
                        record_fetched_sources(
                            _ro_res, _act, _ro_payload, _mission_sources, _dead_urls,
                            _dead_url_originals, _resolved_urls, persisted=_member_records,
                        )
                        record_calibre_fetch_text(
                            _ro_res, _act, _ro_payload, _mission_sources,
                            persisted=_member_records,
                        )
                        record_bible_source(
                            _ro_res, _act, _ro_payload, _mission_sources,
                            persisted=_member_records,
                        )
                        record_workspace_read_sources(
                            _ro_res, _act, _ro_payload, _mission_sources,
                            persisted=_member_records,
                            clone_records=_clone_records,
                        )
                        # Remember the exact window for write-mode refusals after
                        # a cut-off write (a full re-read adds nothing).
                        record_workspace_read(
                            _write_read_history,
                            _act,
                            _ro_payload,
                            (_ro_res.get("detail") if isinstance(_ro_res, dict) else None),
                            iter_num,
                        )
                        _note_named_evidence_fetch(_act, _ro_payload, _ro_res)
                        if (
                            isinstance(_ro_res, dict)
                            and str(_ro_res.get("status") or "").upper()
                            in ("SUCCESS", "OK", "PARTIAL")
                            and not is_tool_failure(_ro_res)
                        ):
                            for _src_key in source_keys_for_call(
                                _act, _ro_payload, _ro_res
                            ):
                                if _src_key in _mission_sources:
                                    _source_fetch_steps.setdefault(_src_key, iter_num)
                        if (
                            _act == "workspacebrowserequest"
                            and isinstance(_ro_res, dict)
                            and str(_ro_res.get("status") or "").upper() == "SUCCESS"
                            and str(
                                (_ro_payload or {}).get("sub_action")
                                or (_ro_payload or {}).get("action")
                                or ""
                            ).lower() == "read_file"
                        ):
                            _wb_detail = _ro_res.get("detail") or {}
                            if isinstance(_wb_detail, dict):
                                record_workspace_browse_source(
                                    _mission_sources,
                                    str(_wb_detail.get("workspace_id") or (_ro_payload or {}).get("target_workspace_id") or ""),
                                    str(_wb_detail.get("file_path") or (_ro_payload or {}).get("path") or ""),
                                    str(_wb_detail.get("content") or ""),
                                    persisted=_member_records,
                                )
                        _member_persist.append(_member_records)
                        _persist_records.extend(_member_records)
                        record_dead_suggestions(_ro_res, _ro_payload, _dead_url_suggestions)
                        _search_result_urls.extend(
                            url for url in search_result_urls(_ro_res)
                            if url not in _search_result_urls
                        )
                        if is_tool_failure(_ro_res):
                            continue
                        if _act in ("websearchrequest", "webreadrequest", "webscraperequest", "webscraperrequest"):
                            _web_research_calls += 1
                        _verified_files.update(non_code_verified_files(_act, _ro_payload, _written_files, cited_reports=_gated_report_paths()))
                    # One on-record tool_result/result event per batch member,
                    # not just one combined observation for the whole group.
                    await record_read_only_batch_members(
                        _ro_group,
                        _ro_results,
                        events,
                        stream_event,
                        persisted_by_member=_member_persist,
                        batch_persisted=_persist_records,
                    )
                    if _persist_records:
                        try:
                            _source_files.update(
                                await persist_source_records(
                                    workspace_id, _persist_records, _citation_user_context
                                )
                            )
                        except Exception as _persist_err:
                            log.warning(f"[AgentLoop] Could not persist batch sources: {_persist_err}")
                    _observe_research_turn(_ro_group, _ro_results)
                    log.info(
                        f"[AgentLoop] Parallel read-only batch: {len(_ro_group)} call(s) "
                        f"executed concurrently ({len(_ro_successes)} succeeded)."
                    )
                    action_log.append(
                        f"ITERATION {iter_num}: Executed {len(_ro_group)} read-only tool calls "
                        f"in parallel ({', '.join(str(c.get('action')) for c in _ro_group)}). "
                        f"Results are in LAST TOOL RESULT."
                    )
                    _batch_rest = batch[len(_ro_group):]
                    if _batch_rest:
                        pending_batch.extend(_batch_rest)
                    tool_data = None
                    continue
                tool_data = batch.pop(0)
                pending_batch.extend(batch)
                log.info(f"[AgentLoop] Batching {len(batch) + 1} tool calls from one inference.")
            else:
                tool_data = extract_action_json(
                    ans, meta=_extraction_meta, stop_reason=_done_reason
                )
                _truncated_mutation = _extraction_meta.get("truncated_write") or _extraction_meta.get("truncated_action")
                if _truncated_mutation and not _extraction_meta.get("_correction_logged"):
                    _cut_off_chars = int(
                        _extraction_meta.get("truncated_chars") or len(ans)
                    )
                    if _extraction_meta.get("truncated_write"):
                        _cut_off_correction = _truncated_write_correction(_cut_off_chars)
                    else:
                        _cut_off_correction = _truncated_action_correction(_cut_off_chars)
                    if _extraction_meta.get("truncated_write"):
                        # Steer to the exact next pending section inside the
                        # live output budget, not a generic smaller step.
                        _cut_off_hint, _cut_off_next_step, _cut_off_patch_anchor = (
                            await _cut_off_section_guidance()
                        )
                        if _cut_off_next_step:
                            _write_mode = True
                            _cut_off_correction = cut_off_section_correction(
                                _cut_off_chars,
                                _section_pending_path,
                                _section_pending_titles,
                                _live_num_predict(),
                                evidence_hint=_cut_off_hint,
                                patch_anchor=_cut_off_patch_anchor,
                            )
                            _cut_off_digest = _section_digest(
                                _section_pending_path,
                                _section_pending_titles[0]
                                if _section_pending_titles
                                else "",
                            )
                            if _cut_off_digest:
                                _cut_off_correction = (
                                    f"{_cut_off_correction}\n\n{_cut_off_digest}"
                                )
                        _write_truncated_notice = truncated_write_notice(
                            _section_pending_path, next_step=_cut_off_next_step
                        )
                    log.warning(
                        "[AgentLoop] Refusing a mutating call recovered from a cut-off "
                        f"reply ({_cut_off_chars} chars); steering to one named section "
                        "within the output budget."
                    )
                    action_log.append(f"ITERATION {iter_num}: {_cut_off_correction}")
                    _extraction_meta["_correction_logged"] = True
            if not isinstance(tool_data, dict):
                tool_data = None
            if _first_section_fetch_notice is None and isinstance(tool_data, dict):
                # A single-object reply is not a batch, so the allowance above
                # saw no call; try the call the loop is about to execute.
                _first_section_fetch_notice = await _allow_first_section_research(
                    tool_data
                )

            # Honest per-iteration observability: which guidance branch the pipeline
            # showed the model this turn, and how many tool calls it returned. Makes
            # batching/convergence measurable from logs instead of inferred.
            _returned_calls = (len(batch) + 1) if batch else (1 if tool_data else 0)
            log.info(
                f"[AgentLoop] Guidance branch={_guidance_branch!r} | "
                f"model returned {_returned_calls} tool call(s)"
            )

            if not tool_data and (
                _extraction_meta.get("truncated_write") or _extraction_meta.get("truncated_action")
            ):
                # A mutating call was present but its reply hit the output limit.
                # The cut-off correction is already in the action log; never
                # execute a half step and never fall through to prose recovery.
                continue
            if not tool_data and _contains_workspace_write(ans):
                # The reply clearly wants to write a file, but the JSON could not
                # be recovered. Never fall through to prose recovery, which used
                # to invent `file_path=':'`; ask for the write in smaller parts.
                _write_problem = str(_extraction_meta.get("malformed_error") or "")
                log.warning(
                    "[AgentLoop] WorkspaceFileWriteRequest present but unparseable"
                    f"{(': ' + _write_problem) if _write_problem else ''}; "
                    "asking the model to split the write."
                )
                action_log.append(
                    f"ITERATION {iter_num}: Your WorkspaceFileWriteRequest could not be parsed"
                    f"{(': ' + _write_problem) if _write_problem else ''}. "
                    "This usually means the 'content' string contains unescaped quotes or raw "
                    "newlines, or the reply was truncated. Do NOT describe the write in prose. "
                    "Re-send the file in smaller parts: first write the beginning with "
                    "WorkspaceFileWriteRequest, then extend it with WorkspaceFilePatchRequest "
                    "(old_text = the current tail of the file, new_text = that tail plus the "
                    "next part)."
                )
                continue

            if not tool_data and _extraction_meta.get("malformed_tool_call"):
                # The reply clearly contained a tool call the runtime could not
                # parse or validate. Never fall through to the generic nudge or
                # prose recovery: tell the model the exact problem (JSON error
                # with line/column and excerpt, or the invalid field by name) and
                # count it as a malformed call in the idle accounting.
                _correction = _malformed_tool_correction(_extraction_meta)
                log.warning(
                    "[AgentLoop] Malformed tool call: "
                    f"{_extraction_meta.get('malformed_error')!r}; returning the "
                    "exact error to the model."
                )
                action_log.append(f"ITERATION {iter_num}: {_correction}")
                _consecutive_no_tool += 1
                continue

            # FALLBACK: the local 35B model frequently emits a numbered prose
            # plan ("1. WorkspaceCreateRequest ... 2. GitOperationRequest action
            # 'push' ...") instead of JSON. Recover those tool calls so Raven
            # actually executes work instead of "completing" with 0 tool calls.
            if not tool_data:
                from services.gateway.prose_tools import extract_action_prose

                prose = extract_action_prose(ans)
                if prose:
                    tool_data = prose.pop(0)
                    pending_batch.extend(prose)
                    log.info(
                        f"[AgentLoop] Recovered {len(prose) + 1} prose tool call(s) "
                        f"from non-JSON model output."
                    )

        # Normalize alternative schemas: { "name": "...", "parameters": {...} } -> { "action": "...", "payload": {...} }
        if tool_data:
            # Handle "tool", "operation", or "command" keys used as "action"
            if "tool" in tool_data and "action" not in tool_data:
                tool_data["action"] = tool_data.pop("tool")
            if "operation" in tool_data and "action" not in tool_data:
                tool_data["action"] = tool_data.pop("operation")
            if "command" in tool_data and "action" not in tool_data:
                tool_data["action"] = tool_data.pop("command")

            # Handle standard "name" (OpenAI/Ollama format)
            if "name" in tool_data and "action" not in tool_data:
                tool_data["action"] = tool_data.pop("name")

            # Handle "arguments" or "parameters" keys used as "payload"
            if "arguments" in tool_data and "payload" not in tool_data:
                tool_data["payload"] = tool_data.pop("arguments")
            if "parameters" in tool_data and "payload" not in tool_data:
                tool_data["payload"] = tool_data.pop("parameters")

            # Handle "function" nesting (Legacy OpenAI format)
            if "function" in tool_data and "action" not in tool_data:
                tool_data["action"] = tool_data["function"].get("name", "")
                tool_data["payload"] = tool_data["function"].get("arguments", {})

            # Structural gate: every extraction path (batch, single, prose
            # recovery, pending_batch continuation) must funnel through the same
            # validation. A malformed file-write/read/patch call (e.g. a
            # truncated bag-of-words dict with file_path ":" and content ":") is
            # REJECTED here so it is never dispatched to the execution service.
            # We steer the model to re-emit a well-formed call instead.
            if not _valid_structured_tool(tool_data):
                _tool_problem = _structured_tool_problem(tool_data) or (
                    "missing/invalid file_path or content"
                )
                log.warning(
                    f"[AgentLoop] Rejected malformed tool call (action="
                    f"{tool_data.get('action') or tool_data.get('@type')}, "
                    f"file_path={tool_data.get('file_path')!r}): {_tool_problem}; "
                    f"re-prompting for a well-formed call."
                )
                action_log.append(
                    f"ITERATION {iter_num}: Your tool call was malformed: "
                    f"{_tool_problem}. Emit a single valid JSON object with a real "
                    f"file_path and complete content, e.g. "
                    f'{{"@type":"WorkspaceFileWriteRequest","file_path":"envdiff/core.py",'
                    f'"content":"..."}}.'
                )
                tool_data = None
                _consecutive_no_tool += 1
                continue

            if tool_data:
                log.info(f"[AgentLoop] Normalized Tool Data: {tool_data}")

        # Validation: If we don't have a valid action at this point, we MUST re-prompt.
        if not tool_data or not tool_data.get("action"):
            # Blank/whitespace-only response is a failure; re-prompt
            if not ans or not ans.strip():
                log.warning(f"[AgentLoop] Empty response on iter {iter_num}; re-prompting...")
                action_log.append(f"ITERATION {iter_num}: Model returned empty response; forcing correction.")
                continue

            # If tool_data exists but has no action, it might be a malformed JSON that parsed but is missing keys
            if tool_data and not tool_data.get("action"):
                log.warning(f"[AgentLoop] Tool data missing 'action' key: {tool_data}")
                action_log.append(f"ITERATION {iter_num}: Your JSON is missing the 'action' key. Use one of the provided tool names.")
                continue

            # If it's just yapping without a JSON block
            log.warning(f"[AgentLoop] No valid tool call found in textual response (iter {iter_num})")
            _consecutive_no_tool += 1

            # EARLY COMPLETION: the model has already produced successful tool
            # calls and now replies with a clear "I'm done" statement (e.g.
            # "mission complete", "successfully created <repo>"). Treat this as a
            # genuine completion signal and terminate cleanly; do NOT keep
            # nudging a correctly-finished agent to emit more tool calls, which
            # would loop it into "complete -> re-prompt -> complete" for
            # MAX_IDLE_NUDGES turns.
            if successful_tool_calls > 0 and ans:
                _ans_l = ans.lower()
                _still_open = _discipline.open_objectives()
                _unverified_pending = pending_verification(_written_files, _verified_files)
                _citation_problems = 0
                _citation_salvage = None
                if not _still_open and any(ind in _ans_l for ind in COMPLETION_INDICATORS):
                    (
                        _cite_may_complete,
                        _cite_unverified,
                        _cite_problems,
                        _cite_path,
                    ) = await _citation_gate()
                    if _cite_may_complete and _cite_unverified and _cite_path:
                        _citation_salvage = salvage_report_completion_text(
                            _cite_path, _cite_problems
                        )
                    elif not _cite_may_complete:
                        _citation_problems = len(_cite_problems)
                _hold = completion_hold_kind(ans, _still_open, _unverified_pending)
                if _citation_problems and _hold != "objectives":
                    # Citation problems outrank verification: a report full of
                    # unsupported claims is worse than one that was never linted.
                    _hold = "citations"
                # A completion signal never wins over a missing deliverable.
                if (
                    _hold is not None or any(ind in _ans_l for ind in COMPLETION_INDICATORS)
                ) and await _missing_deliverable():
                    _hold = "deliverable"
                if _hold == "objectives":
                    # Objectives were set and are not all done: words alone do not end it.
                    log.info(f"[AgentLoop] Completion phrase with open objectives {_still_open}; asking for the debrief.")
                    action_log.append(
                        f"ITERATION {iter_num}: You said the mission is complete, but these objectives are not "
                        f"done or dropped: {', '.join(_still_open)}. Finish them (or drop them with a note via "
                        f"MissionObjectivesRequest), then call MissionCompleteRequest."
                    )
                elif _hold == "citations":
                    log.warning(
                        f"[AgentLoop] Completion phrase but {_citation_problems} citation problem(s); "
                        "holding until sources are fetched or claims removed."
                    )
                    continue
                elif _hold == "verification":
                    # Verification gate beats the completion phrase: files were
                    # written but never linted/tested, so the mission is not done.
                    _verification_nudge_sent = True
                    log.warning(
                        f"[AgentLoop] Completion phrase but unverified writes {_unverified_pending}; "
                        f"nudging for lint/test before finish."
                    )
                    action_log.append(
                        f"ITERATION {iter_num}: You said the mission is complete, but these files were "
                        f"written and never verified: {', '.join(_unverified_pending)}. Run the standard "
                        f"static check and the real test/selftest for the language you wrote, fix any "
                        f"failure, then say Mission complete."
                    )
                elif _hold == "deliverable":
                    # Fall through to the idle nudge below: the runaway guard
                    # still ends a mission that never writes the deliverable.
                    log.warning(
                        "[AgentLoop] Completion phrase but a required deliverable has not been written; holding."
                    )
                elif _hold is None and any(ind in _ans_l for ind in COMPLETION_INDICATORS):
                    if _citation_salvage:
                        ans = _citation_salvage
                        action_log.append(f"ITERATION {iter_num}: {ans}")
                    log.info(f"[AgentLoop] Completion signal detected in text reply after {successful_tool_calls} tool call(s). Terminating mission as complete.")
                    _completed_cleanly = True
                    await _clear_checkpoint()
                    break

            if agent_iter > 0 and successful_tool_calls > 0:
                # OpenCode-orchestrator idle-boundary rule: the RUNTIME decides
                # "done", not the model. If files were written but never verified
                # (linted/tested), force one verification step before finishing.
                if not _verification_nudge_sent:
                    unverified = pending_verification(_written_files, _verified_files)
                    if unverified:
                        _verification_nudge_sent = True
                        log.warning(f"[AgentLoop] Unverified writes {unverified}; nudging for lint/test before finish.")
                        action_log.append(
                            f"ITERATION {iter_num}: You changed files ({', '.join(unverified)}) "
                            f"but have NOT verified them. Before finishing, run the standard STATIC CHECK "
                            f"for the language you wrote and confirm it PASSES; do NOT consider the "
                            f"mission complete until it is clean:\n"
                            f"  - Python:        `ruff check .` (+ `python -m pyflakes .`). Fix EVERY issue, "
                            f"especially `F821`/`F405` 'undefined name'; that almost always means a MISSING "
                            f"IMPORT (add `from raylib import *` / `import raylib as rl`, or the right module). "
                            f"A static check catches these WITHOUT running the program; a runtime NameError "
                            f"means you shipped broken code.\n"
                            f"  - JS/TS:         `eslint .` (TS also: `tsc --noEmit`).\n"
                            f"  - Shell:         `shellcheck`.\n"
                            f"  - Go:            `gofmt -l .` + `go vet ./...`.\n"
                            f"  - Rust:          `rustfmt --check` (+ `cargo check`).\n"
                            f"  - C/C++:         `gcc -fsyntax-only` / `g++ -fsyntax-only`.\n"
                            f"  - Java:          `javac -d /dev/null File.java`.\n"
                            f"  - Ruby/Lua/PHP:  `ruby -c` / `luac -p` / `php -l`.\n"
                            f"  - JSON/YAML:     `python -m json.tool` / `yamllint`.\n"
                            f"Then run the real test/selftest (e.g. `pytest`, `npm test`, `--selftest`)."
                        )
                        continue
                # STALLED-COMPLETION: the model made real progress, everything it
                # wrote is verified, and it has now produced two consecutive
                # text-only replies without a tool call even after nudging.
                # It is finished (regression: model wrote answer.md, verified it,
                # but never uttered a COMPLETION_INDICATOR phrase, so the
                # early-completion check above never fired and it looped until
                # MAX_IDLE_NUDGES -> runaway ERROR). A verified stall is success:
                # the final text reply IS the deliverable summary.
                # Extra guards: a real artifact must exist in the workspace
                # (_written_files non-empty) and no queued batch call may be
                # pending; otherwise a stall after a rejected/malformed write
                # would "complete" a mission whose deliverable was never created
                # (regression: flyer mission stalled after the write call was
                # rejected as malformed and the mission ended without a PDF).
                if (
                    _consecutive_no_tool >= 2
                    and not pending_batch
                ):
                    # The model believes it is done. Accept completion only when
                    # real artifacts exist: either files we tracked as written AND
                    # verified, or (for media/graphics missions where the model
                    # generates artifacts via shell/TTS instead of file-writes)
                    # actual entries in the mission workspace listing.
                    _gate_ok = bool(_written_files) and not pending_verification(_written_files, _verified_files)
                    if not _gate_ok and workspace_id:
                        try:
                            _uc = {
                                "user": creds.user,
                                "is_admin": creds.is_admin,
                                "api_key": creds.api_key,
                                "ha_url": creds.ha_url,
                                "ha_token": creds.ha_token,
                            }
                            async with shared_http_client() as _gc:
                                _list = await _gc.post(
                                    f"{WORKSPACE_RUNTIME_SVC}/files/list",
                                    json={
                                        "workspace_id": workspace_id,
                                        "relative_path": ".",
                                        "recursive": True,
                                        "include_dirs": False,
                                        "max_entries": 500,
                                        "user_context": _uc,
                                    },
                                    headers={"X-Internal-Secret": INTERNAL_SECRET},
                                    timeout=aiohttp.ClientTimeout(total=15.0),
                                )
                                _entries = (await _list.json()).get("entries") or [] if _list.status == 200 else []
                                _entries = deliverable_entries(_entries)
                            if _entries:
                                _gate_ok = True
                                log.info(f"[AgentLoop] Workspace listing shows {len(_entries)} artifact(s); treating stalled media/graphics mission as complete.")
                                # Independent verification of media artifacts: a
                                # listed file is only trustworthy if it is actually
                                # the playable format its name claims. Fetch a small
                                # bounded sample of audio/video files and sniff their
                                # magic bytes; results land in the logs so mission
                                # output carries the verification evidence.
                                _media_entries = [e for e in _entries if media_extension(e.get("path") or e.get("name")) in MEDIA_EXTS][:4]
                                for _me in _media_entries:
                                    _me_path = str(_me.get("path") or _me.get("name"))
                                    try:
                                        async with shared_http_client() as _mc:
                                            _me_raw = await _mc.post(
                                                f"{WORKSPACE_RUNTIME_SVC}/files/raw",
                                                json={
                                                    "workspace_id": workspace_id,
                                                    "relative_path": _me_path,
                                                    "user_context": _uc,
                                                },
                                                headers={"X-Internal-Secret": INTERNAL_SECRET},
                                                timeout=aiohttp.ClientTimeout(total=30.0),
                                            )
                                            _me_len = _me_raw.headers.get("Content-Length")
                                            if _me_len and int(_me_len) > 32 * 1024 * 1024:
                                                log.warning(f"[AgentLoop] Media artifact {_me_path}: SKIPPED (too large to validate)")
                                                continue
                                            _me_bytes = await _me_raw.read()
                                        _mv = validate_media_bytes(_me_bytes, _me_path)
                                        if _mv["valid"]:
                                            log.info(f"[AgentLoop] Media artifact {_me_path}: VALID {(_mv['format'] or '?').upper()} ({len(_me_bytes)} bytes)")
                                        else:
                                            log.warning(f"[AgentLoop] Media artifact {_me_path}: INVALID: {'; '.join(_mv['issues'])}")
                                    except Exception as _me_e:
                                        log.warning(f"[AgentLoop] Media validation of {_me_path} failed: {_me_e}")
                        except Exception as _ge:
                            log.warning(f"[AgentLoop] Workspace listing check failed on stall: {_ge}")
                    if _gate_ok and _discipline.open_objectives():
                        # A verified stall is not the end while objectives are open; the
                        # MAX_IDLE_NUDGES guard below still ends a mission that never moves.
                        _gate_ok = False
                        action_log.append(
                            f"ITERATION {iter_num}: Objectives still open: {', '.join(_discipline.open_objectives())}. "
                            f"Finish them or drop them with a note, then call MissionCompleteRequest."
                        )
                    if _gate_ok and await _missing_deliverable():
                        _gate_ok = False
                    if _gate_ok:
                        _cite_salvage = None
                        if _citations_required() and _gated_report_paths():
                            # A gated report is never "verified" by cat/wc/grep;
                            # only the citation gate can clear it.
                            (
                                _cite_may_complete,
                                _cite_unverified,
                                _cite_problems,
                                _cite_path,
                            ) = await _citation_gate()
                            if _cite_may_complete and _cite_unverified and _cite_path:
                                _cite_salvage = salvage_report_completion_text(
                                    _cite_path, _cite_problems
                                )
                            elif not _cite_may_complete:
                                log.warning(
                                    f"[AgentLoop] Stalled completion held: "
                                    f"{len(_cite_problems)} citation problem(s) remain."
                                )
                                _gate_ok = False
                    if _gate_ok:
                        if _cite_salvage:
                            ans = _cite_salvage
                            action_log.append(f"ITERATION {iter_num}: {ans}")
                        log.info(f"[AgentLoop] {_consecutive_no_tool} consecutive no-tool replies after {successful_tool_calls} successful tool call(s) with a verified artifact and nothing queued; treating as completion.")
                        _completed_cleanly = True
                        await _clear_checkpoint()
                        break
                # The mission is multi-step; a plan-as-text reply is NOT "done".
                # Nudge the agent to keep executing tool calls instead of ending
                # the loop after the first one. Only give up once it has stalled
                # for MAX_IDLE_NUDGES consecutive no-tool replies (runaway guard).
                if _consecutive_no_tool >= MAX_IDLE_NUDGES:
                    log.error(f"[AgentLoop] {_consecutive_no_tool} consecutive no-tool replies after {successful_tool_calls} tool call(s). Terminating to prevent runaway.")
                    _never_written = await _missing_deliverable()
                    ans = (
                        (
                            f"MISSION STOPPED: required deliverable never written: {_never_written}. "
                            if _never_written else ""
                        )
                        + "ERROR: Agent stalled: produced no tool calls for several turns after making progress. "
                        + "Last response: " + (ans[:200] if ans else "empty")
                        + "\n\nPOSSIBLE CAUSES:\n"
                        "- The model got confused by its own output and needs a fresh prompt\n"
                        "- A tool call was syntactically invalid and was silently ignored\n"
                        "- The model ran out of context or hit a quality ceiling\n\n"
                        "RECOMMENDED FIX: Retry the mission with a more specific, step-by-step prompt. "
                        "Break the work into smaller subtasks (e.g. 'Step 1: create the workspace, Step 2: write the file, Step 3: run the test'). "
                        "If the issue persists, increase the model size or reduce the mission scope."
                    )
                    await _clear_checkpoint()
                    break
                log.warning(f"[AgentLoop] Textual reply after progress (idle {_consecutive_no_tool}/{MAX_IDLE_NUDGES}); nudging to continue with tool calls.")
                action_log.append(
                    f"ITERATION {iter_num}: You described the next step but did not emit a tool "
                    f"call. The mission is NOT complete; you must keep executing it with tool "
                    f"calls (e.g. WorkspaceShellRequest to run `gh repo create`, "
                    f"WorkspaceFileWriteRequest to write files, then git add/commit/push). Emit "
                    f"the next concrete tool call now; do not stop at a description. "
                    f"If you have genuinely finished everything the mission asked for, "
                    f"call MissionCompleteRequest(summary=..., verification=...) "
                    f"(or end your reply with: Mission complete.)."
                )
                continue

            if agent_iter >= 3:
                log.error(f"[AgentLoop] No valid tool calls after {agent_iter + 1} iterations. Terminating to prevent runaway.")
                ans = "ERROR: Agent failed to produce valid tool calls after multiple attempts. Last response: " + (ans[:200] if ans else "empty")
                await _clear_checkpoint()
                break

            log.info(f"[AgentLoop] Re-prompting for autonomous tool execution (iter {agent_iter + 1})...")
            action_log.append(f"ITERATION {iter_num}: Your response did not contain a valid JSON tool call. Every mission step MUST be a tool call.")
            continue

        # Tool Name Resolution Pipeline
        # 1. Normalize: strip underscores/spaces, lowercase -> canonical form
        # 2. Short-alias lookup for semantic names (read_file, shell, etc.)
        # 3. Regex pattern matching for common hallucinations
        # 4. Fuzzy match fallback with helpful error message
        raw_action = str(tool_data.get("action") or tool_data.get("operation") or "")
        action_name = re.sub(r'[\s_]+', '', raw_action).lower()

        # Git verb fast-path
        # The model emits git verbs like `repo_create` / `git_commit`; after
        # underscore-stripping these become `repocreate` / `gitcommit`, which are
        # NOT in ALLOWED_TOOLS. The Tier-3 fuzzy matcher would then corrupt them
        # (e.g. `repocreate` fuzzy-matches `note_create` at ratio 0.667 and the
        # call fails as "Unknown action: note_create"). Route any recognized git
        # verb to `gitoperationrequest` up front so it is never fuzzy-hijacked.
        if action_name in _GIT_VALID_ACTIONS or action_name in {
            "git" + v for v in _GIT_VALID_ACTIONS
        } or action_name in {v.replace("_", "") for v in _GIT_VALID_ACTIONS}:
            action_name = "gitoperationrequest"

        if action_name not in ALLOWED_TOOLS:
            short_action = raw_action.lower().strip()

            # Tier 1: Exact short aliases (semantic names that don't normalize)
            action_map_aliases = {
                "read_file": "workspacefilereadrequest",
                "write_file": "workspacefilewriterequest",
                "filewriterequest": "workspacefilewriterequest",
                "patch_file": "workspacefilepatchrequest",
                "lint_file": "workspacelintrequest",
                "ripgrep": "workspacesearchrequest",
                "grep": "workspacesearchrequest",
                "search": "workspacesearchrequest",
                "shell": "workspaceshellrequest",
                "run": "workspaceshellrequest",
                "shellcommand": "workspaceshellrequest",
                "browse": "webreadrequest",
                "browse_workspace": "workspacebrowserequest",
                "workspace_browse": "workspacebrowserequest",
                "webread": "webreadrequest",
                "edit_file": "workspacefilepatchrequest",
                "file_patch": "workspacefilepatchrequest",
                "apply_patches": "workspacefilepatchrequest",
                "status": "gitoperationrequest",
                "add": "gitoperationrequest",
                "commit": "gitoperationrequest",
                "push": "gitoperationrequest",
                "pull": "gitoperationrequest",
                "diff": "gitoperationrequest",
                "log": "gitoperationrequest",
                "branch": "gitoperationrequest",
                "remote": "gitoperationrequest",
                "checkout": "gitoperationrequest",
                "fetch": "gitoperationrequest",
                "merge": "gitoperationrequest",
                "rebase": "gitoperationrequest",
                "stash": "gitoperationrequest",
                "reset": "gitoperationrequest",
                "tag": "gitoperationrequest",
                "clone": "gitoperationrequest",
                "switch": "gitoperationrequest",
                "restore": "gitoperationrequest",
                "show": "gitoperationrequest",
                "init": "gitoperationrequest",
                "restart_service": "controlplanerequest",
                "recall": "ravenrecallrequest",
                "ravenrecall": "ravenrecallrequest",
                "missionhistory": "ravenrecallrequest",
                # Note CRUD hallucinations -> NoteRequest (the only note tool)
                "note_create": "noterequest",
                "note_delete": "noterequest",
                "note_list": "noterequest",
                "note_update": "noterequest",
                "create_note": "noterequest",
                "delete_note": "noterequest",
            }
            if short_action in action_map_aliases:
                action_name = action_map_aliases[short_action]

            # Tier 2: Regex patterns for common hallucinations
            if action_name not in ALLOWED_TOOLS:
                regex_aliases = [
                    (r'.*mission.*objective.*', "missionobjectivesrequest"),
                    (r'.*mission.*(complete|debrief).*', "missioncompleterequest"),
                    (r'.*workspace.*shell.*', "workspaceshellrequest"),
                    (r'.*workspace.*search.*', "workspacesearchrequest"),
                    (r'.*workspace.*list.*', "workspacelistrequest"),
                    (r'.*workspace.*browse.*', "workspacebrowserequest"),
                    (r'.*workspace.*lint.*', "workspacelintrequest"),
                    (r'.*workspace.*read.*', "workspacefilereadrequest"),
                    (r'.*workspace.*write.*', "workspacefilewriterequest"),
                    (r'.*workspace.*patch.*', "workspacefilepatchrequest"),
                    (r'.*workspace.*bootstrap.*', "workspacebootstraprequest"),
                    (r'.*workspace.*create.*', "workspacecreaterequest"),
                    (r'.*workspace.*settings.*update.*', "workspacesettingsupdaterequest"),
                    (r'.*workspace.*setting.*', "workspacesettingsupdaterequest"),
                    (r'.*storage.*file.*read.*', "storagefilereadrequest"),
                    (r'.*storage.*file.*write.*', "storagefilewriterequest"),
                    (r'.*storage.*list.*', "storagelistrequest"),
                    (r'.*storage.*index.*', "storageindexrequest"),
                    (r'.*git.*operation.*', "gitoperationrequest"),
                    (r'.*git.*status.*', "gitoperationrequest"),
                    (r'.*git.*commit.*', "gitoperationrequest"),
                    (r'.*git.*push.*', "gitoperationrequest"),
                    (r'.*git.*pull.*', "gitoperationrequest"),
                    (r'.*night.*light.*', "nightlightrequest"),
                    (r'.*light.*control.*', "lightcontrolrequest"),
                    (r'.*media.*play.*', "mediaplayrequest"),
                    (r'.*media.*status.*', "mediastatusrequest"),
                    (r'.*media.*transport.*', "mediatransportrequest"),
                    (r'.*video.*play.*', "videoplayrequest"),
                    (r'.*tv.*cast.*', "tvcastrequest"),
                    (r'.*climate.*', "climaterequest"),
                    (r'.*security.*', "securityrequest"),
                    (r'.*announcement.*', "announcementrequest"),
                    (r'.*ha.*service.*', "haservicerequest"),
                    (r'.*calendar.*', "calendarrequest"),
                    (r'.*note.*', "noterequest"),
                    (r'.*timer.*', "timerrequest"),
                    (r'.*talk.*', "talkrequest"),
                    (r'.*web.*search.*', "websearchrequest"),
                    (r'.*web.*read.*', "webreadrequest"),
                    (r'.*docker.*log.*', "dockerlogsrequest"),
                    (r'.*docker.*compose.*', "dockercomposerequest"),
                    (r'.*deployment.*', "deploymentrequest"),
                    (r'.*capability.*index.*', "capabilityindexrequest"),
                    (r'.*volume.*inventory.*', "volumeinventoryrequest"),
                    (r'.*system.*learning.*', "systemlearningrequest"),
                    (r'.*discovery.*sync.*', "discoverysyncrequest"),
                    (r'.*identity.*', "identityrequest"),
                    (r'.*audiobookshelf.*', "audiobookshelfrequest"),
                    (r'.*calibre.*', "calibrerequest"),
                    (r'.*bible.*', "biblerequest"),
                    (r'.*llm.*info.*', "llminforequest"),
                    (r'.*context.*search.*', "contextsearchrequest"),
                    (r'.*ha.*config.*', "haconfigrequest"),
                    (r'.*control.*plane.*', "controlplanerequest"),
                    (r'.*restart.*service.*', "controlplanerequest"),
                    (r'.*entity.*search.*', "entitysearchrequest"),
                    (r'.*logbook.*', "logbookrequest"),
                    (r'.*execution.*log.*', "executionlogrequest"),
                    (r'.*raven.*recall.*', "ravenrecallrequest"),
                    (r'.*mission.*history.*', "ravenrecallrequest"),
                ]
                for pattern, target in regex_aliases:
                    if re.match(pattern, short_action):
                        action_name = target
                        break

            # Tier 3: Fuzzy match fallback
            if action_name not in ALLOWED_TOOLS:
                import difflib
                matches = difflib.get_close_matches(action_name, list(ALLOWED_TOOLS), n=1, cutoff=0.6)
                if matches:
                    action_name = matches[0]
                    log.info(f"[AgentLoop] Fuzzy-matched '{raw_action}' -> '{action_name}'")
                else:
                    # Build a helpful tool table for the LLM
                    tool_categories = {
                        "Workspace Tools": ["workspacefilereadrequest", "workspacefilewriterequest", "workspacefilepatchrequest", "workspacelintrequest", "workspacesearchrequest", "workspacelistrequest", "workspacebrowserequest", "workspacebootstraprequest", "workspacecreaterequest", "workspacesettingsupdaterequest"],
                        "Git Tools": ["gitoperationrequest"],
                        "Storage Tools": ["storagefilereadrequest", "storagefilewriterequest", "storagelistrequest", "storageindexrequest"],
                        "Media Tools": ["mediaplayrequest", "mediatransportrequest", "mediastatusrequest", "videoplayrequest", "ttsrequest", "sttrequest", "audiobookregeneraterequest"],
                        "Web Tools": ["websearchrequest", "webreadrequest", "webscraperrequest"],
                        "Docker Tools": ["dockerlogsrequest", "dockercomposerequest"],
                        "HA Tools": ["lightcontrolrequest", "nightlightrequest", "haservicerequest", "climaterequest", "securityrequest", "announcementrequest", "entitysearchrequest", "logbookrequest", "homeeventsqueryrequest", "executionlogrequest", "haconfigrequest"],
                        "Image Tools": ["imagegenerationrequest", "imageeditrequest", "ocrrequest"],
                        "Voice Tools": ["podcastrenderrequest", "speakeridentifyrequest", "listvoicesrequest", "ttsrequest", "sttrequest"],
                        "Other": ["calendarrequest", "noterequest", "timerrequest", "talkrequest", "tvcastrequest", "systemlearningrequest", "discoverysyncrequest", "identityrequest", "identitymanagerequest", "audiobookshelfrequest", "biblerequest", "calibrerequest", "llminforequest", "contextsearchrequest", "deploymentrequest", "capabilityindexrequest", "volumeinventoryrequest", "controlplanerequest", "ravenmissionrequest", "ravenrecallrequest", "redisinspectrequest"],
                    }
                    tool_table = "\n".join(
                        f"  {cat}: {', '.join(offered)}"
                        for cat, tools in tool_categories.items()
                        if (offered := [t for t in tools if not hub_tool_withheld(t)])
                    )
                    closest = difflib.get_close_matches(
                        action_name, [t for t in ALLOWED_TOOLS if not hub_tool_withheld(t)], n=3, cutoff=0.4,
                    )
                    closest_str = f" Closest matches: {', '.join(closest)}." if closest else ""
                    error_msg = (
                        f"SCHEMA ERROR: Unknown tool '{raw_action}'.{closest_str}\n"
                        f"Available tools by category:\n{tool_table}\n"
                        f"Use the EXACT tool name from the list above."
                    )
                    log.warning(f"[AgentLoop] Unknown action: {action_name} (raw: {raw_action})")
                    action_log.append(f"ITERATION {iter_num}: {error_msg}")
                    exec_data = {"status": "ERROR", "message": error_msg}
                    continue

        no_hub = _hub_tool_unavailable(action_name)
        if no_hub is not None:
            log.info(f"[AgentLoop] {action_name} not dispatched: no home hub is set up")
            action_log.append(f"ITERATION {iter_num}: {action_name}: {no_hub['message']}")
            exec_data = no_hub
            continue

        # Shared hard-deadline gate for the single call the model produced and
        # for each batch-continuation call: past 85% of the budget only a
        # write creating the missing deliverable runs; the remaining queued
        # batch steps are discarded with it.
        if _gate_due and _gate_missing:
            _gate_refusal = deliverable_deadline_gate(
                deadline_due=True,
                missing_deliverables=_gate_missing,
                action_name=action_name,
                payload=_call_payload(tool_data),
            )
            if _gate_refusal:
                log.warning(
                    f"[AgentLoop] Deliverable hard deadline: refusing {action_name!r} "
                    f"at iteration {iter_num}/{max_iterations}: {_gate_refusal}"
                )
                pending_batch.clear()
                action_log.append(f"ITERATION {iter_num}: {_gate_refusal}")
                await _record_internal_call(
                    action_name,
                    _call_payload(tool_data),
                    {"status": "REFUSED", "message": _gate_refusal},
                    events,
                    stream_event,
                )
                continue

        # Section escalation for the single call (and batch-continuation
        # calls): between the write-now point and the first section fill,
        # research is refused; past the hard deadline, everything but a
        # deliverable-targeting write/patch is refused, naming the sections.
        if (
            not (_gate_due and _gate_missing)
            and not _first_section_fetch_notice
            and (_escalation_armed or (_gate_due and _section_pending_titles))
        ):
                _gate_normalized = _gate_write_actions(action_name)
                if (
                    _escalation_armed
                    and not _gate_due
                    and _gate_normalized in _RESEARCH_BLOCK_ACTIONS
                    and not (
                        _gate_normalized == "workspaceshellrequest"
                        and _is_verification_or_delivery_shell(_call_payload(tool_data))
                    )
                ):
                    _escalation_research_attempts += 1
                _gate_refusal = deliverable_write_too_large(
                    _gate_normalized,
                    _call_payload(tool_data),
                    _section_pending_path,
                ) or deliverable_writing_gate(
                    escalate=True,
                    deadline_due=_gate_due,
                    pending_sections=_section_pending_titles,
                    deliverable_path=_section_pending_path,
                    action_name=_gate_normalized,
                    payload=_call_payload(tool_data),
                    research_refusal_due=(_escalation_research_attempts % 2 == 0),
                    deliverable_paths=_required_deliverable_paths,
                )
                if _gate_refusal:
                    _gate_refusal = await _with_current_section_patch_anchor(
                        _gate_refusal
                    )
                    log.warning(
                        f"[AgentLoop] Deliverable sections gate: refusing {action_name!r} "
                        f"at iteration {iter_num}/{max_iterations}: {_gate_refusal}"
                    )
                    pending_batch.clear()
                    action_log.append(f"ITERATION {iter_num}: {_gate_refusal}")
                    await _record_internal_call(
                        action_name,
                        _call_payload(tool_data),
                        {"status": "REFUSED", "message": _gate_refusal},
                        events,
                        stream_event,
                    )
                    continue

        # Write-mode: refuse an already-covered re-read or new external research
        # until a section is written. The one-shot first-section research
        # allowance (above) also covers this second gate.
        if _write_mode and not _first_section_fetch_notice:
            _wm_action = _gate_write_actions(action_name)
            _wm_payload = _call_payload(tool_data)
            _wm_patch_anchor = await _current_section_patch_anchor()
            _wm_deliverable_read = bool(
                _wm_patch_anchor
            ) and is_write_mode_deliverable_read(
                _wm_action, _wm_payload, _section_pending_path
            )
            _wm_reason = _write_mode_reason()
            _wm_refusal = write_mode_refusal(
                _wm_action,
                _wm_payload,
                _write_read_history,
                deliverable_path=_section_pending_path,
                pending_sections=_section_pending_titles,
                num_predict=_live_num_predict(),
                patch_anchor=_wm_patch_anchor,
                previous_refusal=_last_write_mode_refusal,
                write_mode_reason=_wm_reason,
            )
            if _wm_refusal:
                _wm_digest = _section_digest(
                    _section_pending_path,
                    _section_pending_titles[0]
                    if _section_pending_titles
                    else "",
                )
                if _wm_digest:
                    _wm_refusal = f"{_wm_refusal}\n\n{_wm_digest}"
                _last_write_mode_refusal = (
                    None if _wm_deliverable_read else _wm_refusal
                )
                log.warning(
                    f"[AgentLoop] Write-mode ({_wm_reason}): "
                    f"{'answering' if _wm_deliverable_read else 'refusing'} "
                    f"{_wm_action!r} at iteration {iter_num}/{max_iterations}: "
                    f"{_wm_refusal}"
                )
                pending_batch.clear()
                action_log.append(f"ITERATION {iter_num}: {_wm_refusal}")
                await _record_internal_call(
                    action_name,
                    _wm_payload,
                    {
                        "status": "OK" if _wm_deliverable_read else "REFUSED",
                        "message": _wm_refusal,
                    },
                    events,
                    stream_event,
                )
                await stream_event("system", f"ITERATION {iter_num}: {_wm_refusal}")
                continue
            _last_write_mode_refusal = None

        await stream_event("action", f"Executing Tool: {action_name}")
        log.info(f"[AgentLoop] Dispatching action: {action_name}")

        try:
            action = action_name
            payload = tool_data.get("payload", tool_data)
            # Defensive: the model sometimes emits a tool call whose payload is
            # null/missing or a JSON *string* (e.g. {"action": "WorkspaceShellRequest",
            # "payload": null}). Assigning into ``payload`` later (user_context,
            # workspace_id, ...) then raises
            #   TypeError: 'NoneType' object does not support item assignment
            # which aborts the whole step. Coerce to a dict so the tool still
            # dispatches (the execution service will return a clean schema error
            # rather than crashing the loop).
            if not isinstance(payload, dict):
                if isinstance(payload, str):
                    try:
                        _parsed = json.loads(payload)
                        payload = _parsed if isinstance(_parsed, dict) else {"value": payload}
                    except (json.JSONDecodeError, ValueError):
                        payload = {"value": payload}
                elif payload is None:
                    payload = {}
                else:
                    payload = {"value": payload}

            action_map = {
                "lightcontrolrequest": (EXECUTION_SVC, "/execute/light"),
                "nightlightrequest": (EXECUTION_SVC, "/execute/night_light"),
                "mediaplayrequest": (EXECUTION_SVC, "/execute/media/play"),
                "mediatransportrequest": (EXECUTION_SVC, "/execute/media/transport"),
                "mediastatusrequest": (EXECUTION_SVC, "/execute/media/status"),
                "videoplayrequest": (EXECUTION_SVC, "/execute/video/play"),
                "tvcastrequest": (EXECUTION_SVC, "/execute/tv_cast"),
                "climaterequest": (EXECUTION_SVC, "/execute/climate"),
                "securityrequest": (EXECUTION_SVC, "/execute/security"),
                "announcementrequest": (EXECUTION_SVC, "/execute/announce"),
                "haservicerequest": (EXECUTION_SVC, "/execute/ha_service"),
                "calendarrequest": (EXECUTION_SVC, "/execute/calendar"),
                "noterequest": (EXECUTION_SVC, "/execute/note"),
                "mealplanrequest": (EXECUTION_SVC, "/execute/meal_plan"),
                "chorerequest": (EXECUTION_SVC, "/execute/chores"),
                "timerrequest": (EXECUTION_SVC, "/execute/timer"),
                "todolistrequest": (EXECUTION_SVC, "/execute/todo"),
                "talkrequest": (EXECUTION_SVC, "/execute/talk"),
                "websearchrequest": (EXECUTION_SVC, "/execute/web_search"),
                "webreadrequest": (EXECUTION_SVC, "/execute/web_read"),
                "webscraperrequest": (EXECUTION_SVC, "/execute/web_scraper"),
                "browserautomationrequest": (EXECUTION_SVC, "/execute/browser"),
                "codesearchrequest": (EXECUTION_SVC, "/execute/code_search"),
                "dockerlogsrequest": (EXECUTION_SVC, "/execute/docker_logs"),
                "dockercomposerequest": (EXECUTION_SVC, "/execute/docker"),
                "gitoperationrequest": (EXECUTION_SVC, "/execute/git"),
                "deploymentrequest": (EXECUTION_SVC, "/execute/deploy"),
                "capabilityindexrequest": (EXECUTION_SVC, "/execute/index_capabilities"),
                "volumeinventoryrequest": (EXECUTION_SVC, "/execute/volumes"),
                "workspacefilereadrequest": (EXECUTION_SVC, "/execute/workspace_file_read"),
                "workspacefilewriterequest": (EXECUTION_SVC, "/execute/workspace_file_write"),
                "workspacefilepatchrequest": (EXECUTION_SVC, "/execute/workspace_file_patch"),
                "multifileeditrequest": (EXECUTION_SVC, "/execute/workspace_multi_edit"),
                "workspacelintrequest": (EXECUTION_SVC, "/execute/workspace_lint"),
                "workspacesearchrequest": (EXECUTION_SVC, "/execute/workspace_search"),
                "workspacelistrequest": (EXECUTION_SVC, "/execute/workspace_list"),
                "workspacebrowserequest": (EXECUTION_SVC, "/execute/workspace_browse"),
                "workspaceshellrequest": (EXECUTION_SVC, "/execute/workspace_shell"),
                "workspacecreaterequest": (WORKSPACE_RUNTIME_SVC, "/workspaces"),
                "workspacesettingsupdaterequest": (WORKSPACE_RUNTIME_SVC, "/workspaces/{workspace_id}"),
                "workspaceportexposerequest": (WORKSPACE_RUNTIME_SVC, "/ports/expose"),
                "workspace_expose_port": (WORKSPACE_RUNTIME_SVC, "/ports/expose"),
                "expose_port": (WORKSPACE_RUNTIME_SVC, "/ports/expose"),
                "port_expose": (WORKSPACE_RUNTIME_SVC, "/ports/expose"),
                "storagefilereadrequest": (EXECUTION_SVC, "/execute/storage_file_read"),
                "storagefilewriterequest": (EXECUTION_SVC, "/execute/storage_file_write"),
                "storagelistrequest": (EXECUTION_SVC, "/execute/storage_list"),
                "workspacebootstraprequest": (WORKSPACE_RUNTIME_SVC, "/workspaces/bootstrap"),
                "systemlearningrequest": (EXECUTION_SVC, "/execute/learning"),
                "redisinspectrequest": (EXECUTION_SVC, "/execute/redis"),
                "discoverysyncrequest": (EXECUTION_SVC, "/execute/discovery_sync"),
                "storageindexrequest": (STORAGE_SVC, "/index/full"),
                "identityrequest": (EXECUTION_SVC, "/execute/identity"),
                "identitymanagerequest": (EXECUTION_SVC, "/execute/identity/manage"),
                "audiobookshelfrequest": (EXECUTION_SVC, "/execute/audiobookshelf"),
                "biblerequest": (EXECUTION_SVC, "/execute/bible"),
                "calibrerequest": (EXECUTION_SVC, "/execute/calibre"),
                "llminforequest": (EXECUTION_SVC, "/execute/llm/info"),
                "contextsearchrequest": (RAG_SVC, "/rag/search"),
                "haconfigrequest": (EXECUTION_SVC, "/execute/ha_config"),
                "entitysearchrequest": (EXECUTION_SVC, "/execute/entity_search"),
                "logbookrequest": (EXECUTION_SVC, "/execute/ha_logbook"),
                "homeeventsqueryrequest": (EXECUTION_SVC, "/execute/home_events"),
                "executionlogrequest": (EXECUTION_SVC, "/execute/logs"),
                "documentbroadcastrequest": (EXECUTION_SVC, "/execute/composite/broadcast"),
                "nightmoderequest": (EXECUTION_SVC, "/execute/composite/night_mode"),
                "dropinrequest": (EXECUTION_SVC, "/execute/drop_in"),
                "ttsrequest": (EXECUTION_SVC, "/execute/tts"),
                "sttrequest": (EXECUTION_SVC, "/execute/stt/transcribe_workspace"),
                "audiobookregeneraterequest": (EXECUTION_SVC, "/execute/audiobook/regenerate"),
                "storagetexttorequest": (EXECUTION_SVC, "/execute/storage_text_to_audio"),
                # _RAVEN_TOOL_TABLE advertises StorageTextToAudioRequest, so it
                # needs a row of its own. It reaches the same storage route as
                # storagetexttorequest, but until now only by way of the fuzzy
                # matcher, which is the hijack this file exists to prevent.
                "storagetexttoaudiorequest": (EXECUTION_SVC, "/execute/storage_text_to_audio"),
                "networkdevicescanrequest": (EXECUTION_SVC, "/discovery/network_scan"),
                "ghrequest": (EXECUTION_SVC, "/execute/gh"),
                # Served by the ImageGenerationRequest branch below, which asks
                # sd_proxy_base_url() for the desktop proxy.
                "imagegenerationrequest": ("", "/v1/images/generations"),
                "ocrrequest": (EXECUTION_SVC, "/execute/ocr"),
                "imageeditrequest": (EXECUTION_SVC, "/execute/image_edit"),
                "podcastrenderrequest": (EXECUTION_SVC, "/execute/podcast_render"),
                "speakeridentifyrequest": (EXECUTION_SVC, "/execute/speaker_identify"),
                "listvoicesrequest": (EXECUTION_SVC, "/execute/list_voices"),
                "controlplanerequest": (CONTROL_PLANE_URL, "/api/restart/{service_name}"),
                # Cross-harness delegation is served in-process below; the
                # placeholder path only keeps svc_base/endpoint defined for the
                # shared dispatch block.
                **{name: ("", "in-process") for name in DELEGATION_ACTIONS},
                "missionobjectivesrequest": ("", "in-process"),
                "missioncompleterequest": ("", "in-process"),
                "sourcequoterequest": ("", "in-process"),
                "ravenrecallrequest": ("", "in-process"),
                "ravenbuildtoolrequest": ("", "in-process"),
                "aicapabilitiesrequest": (EXECUTION_SVC, "/execute/ai_capabilities"),
                # Served in-process below (no HTTP): the path is for the logs.
                **{name: ("", studio_tools.TOOL_PATHS[tool])
                   for tool in studio_tools.TOOL_ACTIONS
                   for name in (tool.lower(),)},
            }

            lookup_action = action.lower().strip() if action else ""

            # INTERCEPTION: route raw workspace-shell git/gh commands through the
            # credentialed, guard-railed git tool. The shell has no git creds, so
            # a model that forgets to use GitOperationRequest (and runs
            # `git push` / `gh repo create` directly) would never authenticate.
            # This is the durable backstop that makes "commit and push" reliable
            # regardless of how the model phrased the request.
            _git_batch = None
            if lookup_action == "workspaceshellrequest" and isinstance(payload, dict):
                _new_action, payload, _git_batch = _route_workspace_shell_to_git(lookup_action, payload)
                if _new_action != lookup_action:
                    log.info("[AgentLoop] Intercepted shell git/gh command -> git tool")
                    # Route the PRIMARY step through the git endpoint (not the
                    # shell endpoint). Without this, `lookup_action` stays
                    # `workspaceshellrequest`, the first git op is POSTed to
                    # /execute/workspace_shell with no `command`, and the shell
                    # handler rejects it ("Neither command nor commands
                    # provided"). Only the secondary batch steps fanned out to
                    # /execute/git, so `add`/`commit` silently broke.
                    lookup_action = _new_action

            if lookup_action in action_map:
                svc_base, endpoint = action_map[lookup_action]

                # RECOVERY: The model sometimes sends a GitOperationRequest whose
                # `action` field holds the *tool type name* ("GitOperationRequest")
                # instead of the actual git verb (add/commit/...). That 422s at the
                # execution service. Normalize it to a valid verb before dispatch.
                if lookup_action == "gitoperationrequest" and isinstance(payload, dict):
                    if "_outer_action" not in payload:
                        payload["_outer_action"] = tool_data.get("action") or tool_data.get("operation") or ""
                    _normalize_git_payload_action(payload)
                    payload.pop("_outer_action", None)

                # A knowledge search returns a few close hits, as on the chat path: the
                # vector index answers every query with its nearest rows otherwise.
                if lookup_action in ("contextsearchrequest", "ragsearchrequest") and isinstance(payload, dict):
                    from services.gateway.config import RAG_SEARCH_MIN_SIMILARITY
                    from services.gateway.tool_registry import (
                        KNOWLEDGE_SEARCH_DEFAULT_K,
                        KNOWLEDGE_SEARCH_MAX_K,
                    )

                    payload.setdefault("user_id", creds.user or "default")
                    try:
                        _k = int(payload.get("k") or KNOWLEDGE_SEARCH_DEFAULT_K)
                    except (TypeError, ValueError):
                        _k = KNOWLEDGE_SEARCH_DEFAULT_K
                    payload["k"] = max(1, min(_k, KNOWLEDGE_SEARCH_MAX_K))
                    payload.setdefault("min_similarity", RAG_SEARCH_MIN_SIMILARITY)

                # RECOVERY: restore promoted sub_action/device_action into payload.action
                if isinstance(payload, dict):
                    restore_tool_sub_action(payload, tool_data, tool_names=ALLOWED_TOOLS)

                # Special handling: WorkspaceSettingsUpdateRequest PATCHes an existing
                # workspace's settings (repo_url, git_remote, default_branch, display_name,
                # ...). The target id lives in the payload; build the PATCH URL from it and
                # strip it from the body sent to workspace_runtime.
                if lookup_action == "workspacesettingsupdaterequest" and isinstance(payload, dict):
                    _ws_id = payload.pop("workspace_id", None) or payload.pop("id", None) or workspace_id
                    if _ws_id:
                        svc_base = WORKSPACE_RUNTIME_SVC
                        endpoint = f"/workspaces/{_ws_id}"

                # WorkspaceCreateRequest: the runtime's `Workspace` model rejects extra
                # keys (e.g. user_context) and REQUIRES `id` + `display_name`. Build a
                # clean payload so creation always succeeds and we can adopt the real id.
                # An id left over from an earlier run is made mission-specific here.
                _skip_user_context = False
                _fresh_from: str | None = None
                _fresh_to: str | None = None
                if lookup_action == "workspacecreaterequest" and isinstance(payload, dict):
                    payload, _fresh_from, _fresh_to = await _prepare_workspace_create_payload(
                        payload,
                        owner_user=creds.user,
                        mission_id=mission_id,
                        assigned_ws=starting_ws_id,
                        created_workspaces=created_workspaces,
                        renamed_workspaces=renamed_workspaces,
                    )
                    _skip_user_context = True

                # ALWAYS inject user_context. Pydantic schemas require it for validation.
                # (Skipped for WorkspaceCreateRequest: the runtime's Workspace model
                # rejects the extra key, which would 422 and break adoption.)
                if not _skip_user_context:
                    _uc = {
                        "user": creds.user,
                        "is_admin": creds.is_admin,
                        # "voice" when recognised by voice alone: handlers refuse
                        # what a voice should not unlock (ha_client, chores).
                        "identified_by": getattr(creds, "identified_by", None),
                        # The agent loop is always Jarvis acting: execution controls only the
                        # entities the hub exposes to voice and chat (homehub exposure.py).
                        "via": "assistant",
                        # The voice satellite a spoken request came from (execution satellite_timers.py).
                        "voice_satellite": getattr(creds, "voice_satellite", None),
                        # The household zone spoken wall-clock times mean (execution timer.py);
                        # None when no zone is configured, and execution falls back itself.
                        "timezone": _household_zone_name(),
                        "family_role": getattr(creds, "family_role", None),
                        "calendar_settings": getattr(creds, "calendar_settings", None) or {},
                        "api_key": creds.api_key,
                        "ha_url": creds.ha_url,
                        "ha_token": creds.ha_token,
                        "nextcloud_url": creds.nextcloud_url,
                        "nextcloud_user": creds.nextcloud_user,
                        "nextcloud_pass": creds.nextcloud_pass,
                        "github_token": creds.github_token,
                        "gitlab_token": creds.gitlab_token,
                        "git_token": creds.git_token,
                        # Per-person media accounts (Music Assistant / Audiobookshelf)
                        # so music, podcasts and audiobooks play under this person,
                        # not the household account.
                        "audiobookshelf_url": getattr(creds, "audiobookshelf_url", None),
                        "audiobookshelf_user": getattr(creds, "audiobookshelf_user", None),
                        "audiobookshelf_pass": getattr(creds, "audiobookshelf_pass", None),
                        "audiobookshelf_api_key": getattr(creds, "audiobookshelf_api_key", None),
                        "mass_url": getattr(creds, "mass_url", None),
                        "mass_token": getattr(creds, "mass_token", None),
                        "mass_server": getattr(creds, "mass_server", None),
                        "mass_user_id": getattr(creds, "mass_user_id", None),
                        "mass_error": getattr(creds, "mass_error", None),
                    }
                    if isinstance(payload, dict):
                        payload["user_context"] = _uc
                        # A dinner is matched against the family cookbook,
                        # which lives in the household account.
                        if lookup_action == "mealplanrequest":
                            from services.gateway.main import cookbook_creds
                            try:
                                payload["shelf_context"] = await cookbook_creds()
                            except Exception:  # the caller's own shelf still plans it
                                log.warning("cookbook unavailable for meal plan matching")
                    # Fan-out payloads (compound git pipelines) also need creds
                    # and the mission workspace id so each step runs scoped.
                    if _git_batch:
                        for _b in _git_batch:
                            if isinstance(_b, dict):
                                _b.setdefault("user_context", _uc)


                # Force workspace-scoped tool calls into the mission's CURRENT working
                # workspace. Once Raven creates its own workspace (via
                # WorkspaceCreateRequest) and we adopt it as `workspace_id`, all
                # subsequent file/shell/git operations run there, overriding any id the
                # model happens to send. This keeps Raven inside the sandbox it created
                # even when the model doesn't reliably carry the id across turns.
                # Defined unconditionally so it is also in scope for the post-call
                # auto-wire check at the end of this block (a first Create Workspace
                # call enters with `workspace_id is None`, so a guarded definition here
                # would raise NameError later).
                _ws_actions = {
                    "workspacefilereadrequest", "workspacefilewriterequest",
                    "workspacefilepatchrequest", "workspaceshellrequest",
                    "workspacesearchrequest", "workspacelistrequest",
                    "workspacelintrequest",
                    "gitoperationrequest", "workspacebootstraprequest",
                    "workspacesettingsupdaterequest",
                    "ocrrequest", "imageeditrequest",
                    "podcastrenderrequest", "speakeridentifyrequest",
                }
                if lookup_action == "workspacefilereadrequest" and isinstance(payload, dict):
                    # Field kit: the agent reads numbered 300-line windows so it can cite and
                    # continue exact lines; other callers (Raven memory, MDM) get plain text.
                    payload.setdefault("line_numbers", True)
                    payload.setdefault("limit_lines", 300)
                if workspace_id and isinstance(payload, dict) and lookup_action in _ws_actions:
                    payload["workspace_id"] = workspace_id
                    if _git_batch:
                        for _b in _git_batch:
                            if isinstance(_b, dict):
                                _b.setdefault("workspace_id", workspace_id)

                # GUARDRAIL: creating a NEW repository must happen in a dedicated
                # workspace Raven acquired for itself, never the default/shared/system
                # workspace. If Raven attempts `gh repo create` (or similar) there, fail
                # loudly so it creates a workspace first instead of polluting a shared one.
                _skip_post = False

                # Cross-harness delegation: the bridge is in-process (see
                # harness_bridge.py) and receives the caller's own credentials,
                # current harness and workspace. It owns depth/cycle guardrails,
                # so AgentLoop only has to surface the structured result.
                if lookup_action in DELEGATION_ACTIONS:
                    _delegation_input = dict(payload) if isinstance(payload, dict) else {}
                    _delegation_input.pop("user_context", None)
                    # The shared skip-post hook below emits this call's
                    # action_payload (once, through _payload_for_action_log).

                    _subagent_forward = None
                    if lookup_action == "delegatesubagentrequest":
                        async def _subagent_forward(ev: dict) -> None:
                            try:
                                phase = str(ev.get("phase") or "step")
                                detail = str(ev.get("detail") or "").strip()
                                note = f"Explorer subagent {phase}"
                                if detail:
                                    note += f": {detail[:300]}"
                                await stream_event("subagent", note)
                            except Exception:
                                pass

                    try:
                        _delegation_result = await run_delegation(
                            action_name,
                            _delegation_input,
                            creds,
                            workspace_id=workspace_id,
                            event_callback=_subagent_forward,
                        )
                    except Exception as _delegation_exc:
                        log.warning(f"[AgentLoop] Delegation {action_name} failed: {_delegation_exc}")
                        _delegation_result = {
                            "status": "ERROR",
                            "message": f"Delegation failed: {_delegation_exc}",
                        }

                    _delegation_status = str(_delegation_result.get("status") or "SUCCESS")
                    _summary = str(
                        _delegation_result.get("summary")
                        or _delegation_result.get("message")
                        or "Delegation finished."
                    )
                    _effective_status = (
                        "ERROR" if _delegation_status in ("ERROR", "REFUSED") else _delegation_status
                    )
                    exec_data = {
                        **_delegation_result,
                        "status": _effective_status,
                        "delegation_status": _delegation_status,
                        "message": _summary,
                    }
                    if _effective_status == "ERROR":
                        await stream_event("result_error", _summary[:500])
                        _consecutive_no_tool += 1
                    else:
                        await stream_event("result_success", _summary[:500])
                        successful_tool_calls += 1
                        _consecutive_no_tool = 0
                        _sig = action_signature(action_name, payload)
                        _recent_actions.append((_sig, True))
                        # Loop history is appended by _record_internal_call below,
                        # in the shared skip-post hook, so this call is recorded
                        # exactly once like every other in-loop tool.
                        if len(_recent_actions) > 12:
                            _recent_actions = _recent_actions[-12:]
                    action_log.append(f"Step {iter_num}: {action} -> {_summary[:500]}")
                    await stream_event(
                        "subagent" if lookup_action == "delegatesubagentrequest" else "delegation",
                        _summary[:500],
                    )
                    _skip_post = True

                # Mission discipline: the checklist and the debrief are handled here,
                # against the loop's own write/verify tracking (mission_discipline.py).
                if lookup_action == "missionobjectivesrequest":
                    exec_data = _discipline.set_objectives(payload)
                    _skip_post = True
                elif lookup_action == "missioncompleterequest":
                    exec_data, _debrief_answer = _discipline.review_debrief(
                        payload, pending_verification(_written_files, _verified_files)
                    )
                    _skip_post = True
                elif lookup_action == "sourcequoterequest":
                    exec_data = await _source_quote_result(
                        payload,
                        _mission_sources,
                        workspace_id=workspace_id,
                        user_context=_citation_user_context,
                        source_files=_source_files,
                    )
                    _skip_post = True

                # Workspace Studio: the same handlers as /api/studio/*, run here as
                # the mission's user. A failed step (tests failing, nothing ran) is
                # FAILURE with the whole answer, never a bare success.
                if lookup_action in STUDIO_TOOL_ACTIONS:
                    _studio_ws = workspace_id or (payload.get("workspace_id") if isinstance(payload, dict) else None)
                    if not _has_valid_workspace_id(_studio_ws):
                        exec_data = {"status": "ERROR", "message": f"{action} needs a workspace_id."}
                    else:
                        try:
                            _studio_result = await studio_tools.call(
                                lookup_action,
                                payload if isinstance(payload, dict) else {},
                                user=creds.user,
                                workspace_id=str(_studio_ws),
                            )
                            exec_data = {
                                "status": "SUCCESS" if _studio_result.get("ok", True) else "FAILURE",
                                "message": studio_tools.summarize(lookup_action, _studio_result),
                                "detail": _studio_result,
                            }
                        except studio_actions.StudioActionError as _studio_err:
                            # The model works around a failed picture or tune; the log is where
                            # a person sees that the studio is broken.
                            log.warning("[AgentLoop] %s failed (HTTP %s): %s", action, _studio_err.status, _studio_err.detail)
                            exec_data = {
                                "status": "ERROR",
                                "message": f"{action} failed (HTTP {_studio_err.status}): {_studio_err.detail}",
                            }
                    _skip_post = True
                _creates_repo = False

                # ImageGenerationRequest: generate an image via the alpaca Stable Diffusion
                # backend, then (optionally) save it straight into the workspace as a binary
                # file. The SD backend only understands prompt/model/size/n, so we strip the
                # workspace fields, call SD, decode the returned PNG, and write it via the
                # workspace_runtime binary file endpoint (content_base64). This keeps the
                # (large) image bytes server-side instead of round-tripping through the model.
                if lookup_action == "imagegenerationrequest" and isinstance(payload, dict):
                    _img_prompt = payload.get("prompt")
                    _img_model = payload.get("model")
                    from services.gateway.studio_assets import forbidden_reason

                    _img_reserved = forbidden_reason(_img_model, payload.get("lora"))
                    _img_size = str(payload.get("size") or "512x512")
                    try:
                        _img_n = int(payload.get("n") or 1)
                    except (TypeError, ValueError):
                        _img_n = 1
                    _img_ws = payload.get("workspace_id") or workspace_id
                    _img_path_raw = payload.get("relative_path")
                    _img_path = str(_img_path_raw) if _img_path_raw is not None else None
                    if not _img_prompt:
                        exec_data = {"status": "ERROR", "message": "ImageGenerationRequest requires a 'prompt'."}
                    elif _img_reserved:
                        exec_data = {"status": "ERROR", "message": _img_reserved}
                    else:
                        try:
                            async with shared_http_client() as _c:
                                _sd = await _c.post(
                                    f"{await sd_proxy_base_url()}/v1/images/generations",
                                    json={
                                        "prompt": _img_prompt, "size": _img_size, "n": _img_n,
                                        **({"model": _img_model} if _img_model else {}),
                                    },
                                    # A picture may wait for the one before it, and for a model to load.
                                    timeout=aiohttp.ClientTimeout(total=studio_media.IMAGE_TIMEOUT_S),
                                )
                                _sd_data = await _sd.json()
                            _items = (_sd_data or {}).get("data") or []
                            _b64 = _items[0].get("b64_json") if _items else None
                            if not _b64 and _items and _items[0].get("url"):
                                async with shared_http_client() as _c2:
                                    _img_r = await _c2.get(_items[0]["url"])
                                    _b64 = base64.b64encode(await _img_r.read()).decode()
                            _img_artifact = None
                            if _b64:
                                try:
                                    _img_bytes = base64.b64decode(_b64)
                                    _img_name = _img_path or "generated-image.png"
                                    _img_artifact = await create_artifact_record(
                                        user_context=_uc,
                                        kind="image",
                                        name=_img_name,
                                        data=_img_bytes,
                                        mime_type=mimetypes.guess_type(_img_name)[0] or "image/png",
                                        workspace_id=_img_ws,
                                        generator="alpaca_sd",
                                        metadata={
                                            "prompt": str(_img_prompt)[:2000],
                                            "model": _img_model,
                                            "size": _img_size,
                                        },
                                    )
                                except Exception as _artifact_error:
                                    log.warning(f"[AgentLoop] image artifact upload failed: {_artifact_error!r}")
                            if not _b64:
                                exec_data = {"status": "ERROR", "message": f"Image generation returned no image: {_sd_data}"}
                            elif _img_ws and _img_path:
                                _img_status, _img_save_data = await _save_b64_artifact(
                                    _img_ws, _img_path, _b64, _uc
                                )
                                if _img_status == 200:
                                    _img_detail = dict(_img_save_data)
                                    if _img_artifact:
                                        _img_detail["artifact"] = _img_artifact
                                    exec_data = {
                                        "status": "SUCCESS",
                                        "message": f"Generated image saved to {_img_path} ({len(_b64)} base64 bytes).",
                                        "detail": _img_detail,
                                    }
                                else:
                                    exec_data = {
                                        "status": "ERROR",
                                        "message": f"Image generated but workspace save failed (status {_img_status}): {_img_save_data.get('detail', '')}",
                                    }
                            else:
                                exec_data = {
                                    "status": "SUCCESS",
                                    "message": f"Image generated ({len(_b64)} base64 bytes). Provide workspace_id + relative_path to save it to the workspace.",
                                    "detail": {
                                        "b64_len": len(_b64),
                                        **({"artifact": _img_artifact} if _img_artifact else {}),
                                    },
                                }
                        except Exception as _e:
                            exec_data = {"status": "ERROR", "message": f"Image generation failed: {_e}"}
                    _skip_post = True

                # TTSRequest: convert text to speech via the execution service (Kokoro /
                # Edge-TTS), then persist the returned base64 audio straight into the
                # workspace as a binary file. Unlike generic tools, /execute/tts returns
                # the audio only as detail.audio_base64 (it does not write a file itself),
                # so if we only relayed the detail back to the model, Raven would have
                # to base64-decode and re-save it by hand (which it reliably forgets to
                # do; mission 36 lost its narration this way). Mirror the image-generation
                # artifact path: decode server-side, write via the workspace_runtime binary
                # endpoint, and return the saved path so the model can verify it.
                if lookup_action == "ttsrequest" and isinstance(payload, dict):
                    _tts_text = payload.get("text") or payload.get("content")
                    _tts_voice = payload.get("voice")
                    _tts_storybook = bool(payload.get("storybook"))
                    _tts_ws = payload.get("workspace_id") or workspace_id
                    _tts_path = payload.get("file_path") or payload.get("relative_path") or payload.get("path") or payload.get("filename")
                    _tts_text_file = payload.get("text_file") or payload.get("source_file")
                    # TTSRequest is on the no-user_context injection list, but the
                    # execution schema REQUIRES user_context for workspace-scoped
                    # calls (tts, workspace_file_read). Synthesize one from creds.
                    _tts_uc = payload.get("user_context")
                    if not _tts_uc:
                        _tts_uc = {
                            "user": creds.user,
                            "is_admin": creds.is_admin,
                            "api_key": creds.api_key,
                            "ha_url": creds.ha_url,
                            "ha_token": creds.ha_token,
                            "nextcloud_url": creds.nextcloud_url,
                            "nextcloud_user": creds.nextcloud_user,
                            "nextcloud_pass": creds.nextcloud_pass,
                            "github_token": creds.github_token,
                            "gitlab_token": creds.gitlab_token,
                            "git_token": creds.git_token,
                        }
                    if not _tts_text and _tts_text_file:
                        # text_file mode: pull the speech text from a workspace file so
                        # long documents never have to be inlined into model context.
                        _tts_text_file_err = "unknown error"
                        try:
                            async with shared_http_client() as _tc:
                                _tf_resp = await _tc.post(
                                    f"{EXECUTION_SVC}/execute/workspace_file_read",
                                    json={"path": _tts_text_file, "workspace_id": _tts_ws, "user_context": _tts_uc},
                                    headers={"X-Internal-Secret": INTERNAL_SECRET},
                                    timeout=aiohttp.ClientTimeout(total=60.0),
                                )
                                _tf_body = await _tf_resp.json()
                            if _tf_resp.status == 200:
                                _tts_text = ((_tf_body or {}).get("detail") or {}).get("content")
                            if not _tts_text:
                                _tts_text_file_err = (_tf_body or {}).get("detail") or str(_tf_body)
                        except Exception as _e:
                            _tts_text = None
                            _tts_text_file_err = f"{_e!r}"
                    if not _tts_text:
                        if _tts_text_file:
                            exec_data = {
                                "status": "ERROR",
                                "message": f"TTSRequest text_file '{_tts_text_file}' could not be read from the workspace: {_tts_text_file_err}",
                            }
                        else:
                            exec_data = {"status": "ERROR", "message": "TTSRequest requires a 'text' (or a 'text_file' pointing at a workspace text file)."}
                    else:
                        try:
                            _t_payload: dict = {"text": _tts_text}
                            if _tts_storybook:
                                _t_payload["storybook"] = True
                            if _tts_voice:
                                _t_payload["voice"] = _tts_voice
                            # TTSRequest is on the no-user_context injection list, but the
                            # execution schema REQUIRES user_context. execute_tts itself
                            # never reads it, so pass the synthesized one from above.
                            _t_payload["user_context"] = _tts_uc
                            async with shared_http_client() as _tc:
                                _tts_resp = await _tc.post(
                                    f"{EXECUTION_SVC}/execute/tts",
                                    json=_t_payload,
                                    headers={"X-Internal-Secret": INTERNAL_SECRET},
                                    # Kokoro is realtime-ish on this box (~250wpm, so a
                                    # 3-6KB narration file can take 2-6 min). Keep the
                                    # TTS timeout generous so long chapters don't die.
                                    timeout=aiohttp.ClientTimeout(total=900.0),
                                )
                                _tts_body = await _tts_resp.json()
                            _tts_detail = (_tts_body or {}).get("detail") or {}
                            _tts_b64 = _tts_detail.get("audio_base64")
                            if not _tts_b64:
                                exec_data = {"status": "ERROR", "message": f"TTS returned no audio: {_tts_body}"}
                            else:
                                # Independent verification: decode the audio and
                                # confirm it is actually a playable audio container
                                # that matches the requested extension. The engine
                                # may return WAV (Kokoro) when the model asked for
                                # .mp3 (or vice versa), instead of failing, the
                                # path is rewritten to the REAL format so the file
                                # is what its name says it is. Garbage output (an
                                # HTML error page, empty bytes, unknown container)
                                # is a hard ERROR; never persist it.
                                _tts_audio = base64.b64decode(_tts_b64) if isinstance(_tts_b64, str) else b""
                                _tts_check = validate_media_bytes(_tts_audio, _tts_path or "audio")
                                if not _tts_check["playable"]:
                                    _tts_problem = "; ".join(_tts_check["issues"]) or "unrecognized content"
                                    exec_data = {
                                        "status": "ERROR",
                                        "message": (
                                            f"TTS returned {len(_tts_audio)} bytes that are NOT valid, "
                                            f"playable audio ({_tts_problem}). Regenerate with a different "
                                            "voice or engine."
                                        ),
                                    }
                                else:
                                    if _tts_path and _tts_check["mismatch"] and _tts_check["format"]:
                                        _old_path = _tts_path
                                        _tts_path = rewrite_media_extension(_tts_path, _tts_check["format"])
                                        _tts_fmt_note = (
                                            f" TTS engine produced {_tts_check['format'].upper()}, so the file "
                                            f"was saved as {_tts_path} instead of {_old_path}."
                                        )
                                    else:
                                        _tts_fmt_note = ""
                                    if _tts_ws and not _tts_path:
                                        exec_data = {"status": "ERROR", "message": "TTS generated audio. Provide a relative_path (e.g. 'narration.wav') and workspace_id to save it to the workspace."}
                                    elif not _tts_ws:
                                        exec_data = {"status": "SUCCESS", "message": f"TTS generated ({len(_tts_b64)} base64 bytes, verified {(_tts_check['format'] or '?').upper()}). Provide workspace_id + relative_path to save it to the workspace.", "detail": {"b64_len": len(_tts_b64)}}
                                    else:
                                        _tts_status, _tts_save_data = await _save_b64_artifact(
                                            _tts_ws, _tts_path, _tts_b64, _uc
                                        )
                                        if _tts_status == 200:
                                            exec_data = {
                                                "status": "SUCCESS",
                                                "message": f"Audio saved to {_tts_path} ({len(_tts_audio)} bytes, verified {_tts_check['format'].upper()}).{_tts_fmt_note}",
                                                "detail": _tts_save_data,
                                            }
                                            # The audio artifact now exists in the workspace. Track it
                                            # as written AND verified (the save itself is the
                                            # artifact), so the stalled-completion gate can fire
                                            # when the model reports done instead of looping into
                                            # the runaway guard (media missions otherwise always
                                            # stall: nothing lands in _written_files).
                                            _written_files.add(_tts_path)
                                            _verified_files.add(_tts_path)
                                        else:
                                            exec_data = {
                                                "status": "ERROR",
                                                "message": f"TTS audio generated but workspace save failed (status {_tts_status}): {_tts_save_data.get('detail', '')}",
                                            }
                        except Exception as _e:
                            exec_data = {"status": "ERROR", "message": f"TTS generation failed: {_e}"}
                            log.warning(f"[AgentLoop] TTSRequest exception: {_e!r}")
                    if exec_data.get("status") != "SUCCESS":
                        log.warning(
                            f"[AgentLoop] TTSRequest result ERROR: {exec_data.get('message', '')}"
                        )
                    else:
                        log.info(f"[AgentLoop] TTSRequest result: {exec_data.get('message', '')}")
                    _skip_post = True

                # STTRequest: transcribe a workspace audio file back to text using
                # Whisper. This is the audiobook/narration VERIFICATION path: the
                # deterministic TTS normalization (scripture refs, years, eras,
                # small numbers) is checked by hearing what the engine actually
                # spoke. Mirror the TTSRequest text_file flow: resolve the file
                # through the execution service, return the transcript to the model.
                if lookup_action == "sttrequest" and isinstance(payload, dict):
                    _stt_path = payload.get("file_path") or payload.get("path") or payload.get("audio_file")
                    _stt_ws = payload.get("workspace_id") or workspace_id
                    try:
                        from services.gateway.orchestrator import resolve_stt_model
                        _stt_model = await resolve_stt_model(str(payload.get("model") or ""))
                    except Exception as _me:
                        _stt_model = ""
                        log.warning("[AgentLoop] STT model setting unavailable: %s", _me)
                    _stt_lang = payload.get("language") or "en"
                    _stt_uc = payload.get("user_context") or _uc
                    if not _stt_path:
                        exec_data = {
                            "status": "ERROR",
                            "message": "STTRequest requires a 'file_path' (workspace-relative audio file, e.g. 'scripture_day_01.wav').",
                        }
                    elif not _stt_model:
                        exec_data = {
                            "status": "ERROR",
                            "message": "STTRequest has no model: set stt_model in Identity settings or pass 'model'.",
                        }
                    else:
                        try:
                            _stt_payload = {
                                "file_path": _stt_path,
                                "workspace_id": _stt_ws,
                                "model": _stt_model,
                                "language": _stt_lang,
                                "user_context": _stt_uc,
                            }
                            async with shared_http_client() as _sc:
                                _stt_resp = await _sc.post(
                                    f"{EXECUTION_SVC}/execute/stt/transcribe_workspace",
                                    json=_stt_payload,
                                    headers={"X-Internal-Secret": INTERNAL_SECRET},
                                    # Whisper transcription of a multi-minute WAV on
                                    # CPU is slow; give it a generous window.
                                    timeout=aiohttp.ClientTimeout(total=900.0),
                                )
                                _stt_body = await _stt_resp.json()
                            _stt_detail = (_stt_body or {}).get("detail") or {}
                            _stt_transcript = _stt_detail.get("transcript") or ""
                            if _stt_transcript:
                                exec_data = {
                                    "status": "SUCCESS",
                                    "message": f"Transcribed {_stt_path} ({len(_stt_transcript)} chars). Transcript follows.",
                                    "detail": {
                                        "transcript": _stt_transcript,
                                        "source_file": _stt_path,
                                        "model": _stt_model,
                                    },
                                }
                            else:
                                exec_data = {
                                    "status": "ERROR",
                                    "message": f"STT returned no transcript: {_stt_body}",
                                }
                        except Exception as _se:
                            exec_data = {"status": "ERROR", "message": f"STT transcription failed: {_se}"}
                            log.warning(f"[AgentLoop] STTRequest exception: {_se!r}")
                    if exec_data.get("status") != "SUCCESS":
                        log.warning(f"[AgentLoop] STTRequest result ERROR: {exec_data.get('message', '')}")
                    else:
                        log.info(f"[AgentLoop] STTRequest result: {exec_data.get('message', '')}")
                    _skip_post = True

                # RavenBuildToolRequest: let Raven discover an existing tool,
                # chain existing tools together, or scaffold + run a brand-new tool.
                # Decision logic lives in tool_builder.decide() (existing -> chain -> build).
                if lookup_action == "ravenbuildtoolrequest" and isinstance(payload, dict):
                    _cap = str(
                        payload.get("capability")
                        or payload.get("capability_description")
                        or payload.get("description")
                        or payload.get("task")
                        or ""
                    ).strip()
                    try:
                        from services.gateway.tool_builder import decide, scaffold_source
                        _decision = decide(_cap)
                        if _decision.get("decision") == "build":
                            _slug = _decision.get("slug")
                            _rel = f"tools/{_slug}.py"
                            _src = scaffold_source(_cap, _slug)
                            # Write the scaffold into the mission workspace if one exists.
                            _bws = workspace_id or payload.get("workspace_id")
                            if _bws:
                                async with shared_http_client() as _bc:
                                    _w = await _bc.post(
                                        f"{WORKSPACE_RUNTIME_SVC}/files/write",
                                        json={
                                            "workspace_id": _bws,
                                            "relative_path": _rel,
                                            "content": _src,
                                            "create_parents": True,
                                            "user_context": _uc,
                                        },
                                        headers={"X-Internal-Secret": INTERNAL_SECRET},
                                        timeout=aiohttp.ClientTimeout(total=30.0),
                                    )
                                    if _w.status != 200:
                                        _decision["write_status"] = f"scaffold write failed: {_w.status}"
                                _decision["tool_path"] = _rel
                            else:
                                _decision["tool_path"] = None
                                _decision.setdefault(
                                    "write_status",
                                    "No workspace assigned yet; create one via WorkspaceCreateRequest, then re-issue this request to write the scaffold.",
                                )
                            exec_data = {
                                "status": "SUCCESS",
                                "decision": _decision,
                                "message": "Build decision computed. " + _decision.get("instruction", ""),
                            }
                        else:
                            exec_data = {
                                "status": "SUCCESS",
                                "decision": _decision,
                                "message": "Use the existing/chain tool(s) listed in 'decision'.",
                            }
                        _skip_post = True
                    except Exception as _e:
                        exec_data = {"status": "ERROR", "message": f"RavenBuildToolRequest failed: {_e}"}
                        _skip_post = True

                # RavenRecallRequest: let Raven introspect its OWN mission history so
                # it can self-diagnose loops (e.g. "I've run --selftest N times; what
                # succeeded before and is the error identical?"). Reads the pullable
                # raven:mission:history:{id} (and raven:mission:loopstate:{id}) we
                # already write every step, returning a capped, scoped summary, never
                # the raw firehose, which would blow the context window.
                if lookup_action == "ravenrecallrequest":
                    # The local 35B sometimes emits a non-dict payload (e.g. a bare
                    # string or an empty list). Coerce it so the call still serves
                    # mission history instead of degrading into "Unknown action"
                    # (which poisons the loop with a spurious error).
                    if not isinstance(payload, dict):
                        payload = {"query": payload} if isinstance(payload, str) and payload.strip() else {}
                    try:
                        _rk = max(1, min(int(payload.get("limit") or 15), 50))
                        _only = str(payload.get("only") or "").lower()
                        _rid = payload.get("mission_id") or mission_id
                        if not _rid and _only not in ("lesson", "lessons"):
                            exec_data = {"status": "ERROR", "message": "RavenRecallRequest requires an active mission_id."}
                        else:
                            _rr = await _get_redis_cmd()
                            _recall_steps: list[dict] = []
                            if _rid:
                                _raw = await _rr.lrange(f"raven:mission:history:{_rid}", -60, -1)
                                _recall_cur: dict | None = None
                                for _ent in _raw:
                                    try:
                                        _o = json.loads(_ent)
                                    except Exception:
                                        continue
                                    _t = _o.get("type")
                                    _d = _o.get("data", "") or ""
                                    if _t == "action":
                                        if _recall_cur:
                                            _recall_steps.append(_recall_cur)
                                        _recall_cur = {"tool": str(_d).replace("Executing Tool: ", "").strip()}
                                    elif _t == "action_payload":
                                        try:
                                            _p = json.loads(_d)
                                        except Exception:
                                            _p = {}
                                        if not isinstance(_p, dict):
                                            _p = {}
                                        if _recall_cur is None:
                                            _recall_cur = {}
                                        if "command" in _p:
                                            _recall_cur["command"] = _p["command"]
                                        _fp = _p.get("file_path") or _p.get("path") or _p.get("relative_path")
                                        if _fp:
                                            _recall_cur["file"] = _fp
                                        if "action" in _p:
                                            _recall_cur["git_action"] = _p["action"]
                                    elif _t in ("result_success", "result_error"):
                                        if _recall_cur is None:
                                            _recall_cur = {}
                                        _recall_cur["status"] = "ERROR" if _t == "result_error" else "SUCCESS"
                                        _recall_cur["outcome"] = str(_d)[:300]
                                        _recall_steps.append(_recall_cur)
                                        _recall_cur = None
                                if _recall_cur:
                                    _recall_steps.append(_recall_cur)
                            if _only == "shell":
                                _recall_steps = [s for s in _recall_steps if "command" in s or s.get("tool") == "workspaceshellrequest"]
                            elif _only == "failed":
                                _recall_steps = [s for s in _recall_steps if s.get("status") == "ERROR"]
                            if _only == "loop":
                                try:
                                    _lp = await _rr.lrange(f"raven:mission:loopstate:{_rid}", -20, -1)
                                    for _l in _lp:
                                        try:
                                            _lo = json.loads(_l)
                                        except Exception:
                                            continue
                                        _recall_steps.insert(0, {
                                            "tool": "LOOP_PROBE",
                                            "status": "LOOP",
                                            "outcome": _lo.get("directive", ""),
                                            "goal": _lo.get("goal", ""),
                                        })
                                except Exception:
                                    pass
                            if _only in ("lesson", "lessons"):
                                from services.gateway import curator_lessons as _curator_lessons
                                _lesson_items = await _curator_lessons.load_lessons_from_redis(_rr)
                                _lesson_payload = _curator_lessons.lessons_for_raven(_lesson_items, max_items=_rk)
                                exec_data = {
                                    "status": "SUCCESS",
                                    "message": "Review-miss lessons (apply before repeating a miss):\n" + str(_lesson_payload["summary"]),
                                    "lessons": _lesson_payload["lessons"],
                                    "count": _lesson_payload["count"],
                                    "open_count": _lesson_payload["open_count"],
                                }
                            else:
                                _recall_steps = _recall_steps[-_rk:]
                                _summary = "\n".join(
                                    f"- {s.get('tool', '?')}"
                                    + (f" cmd={s['command']}" if s.get("command") else "")
                                    + (f" file={s['file']}" if s.get("file") else "")
                                    + f" -> {s.get('status', '?')}"
                                    + (f" | {s['outcome']}" if s.get("outcome") else "")
                                    for s in _recall_steps
                                ) or "(no matching history)"
                                exec_data = {
                                    "status": "SUCCESS",
                                    "message": f"Last {len(_recall_steps)} mission step(s){(' [' + _only + ']') if _only else ''}:\n{_summary}",
                                    "history": _recall_steps,
                                    "count": len(_recall_steps),
                                }
                    except Exception as _e:
                        exec_data = {"status": "ERROR", "message": f"RavenRecallRequest failed: {_e}"}
                    _skip_post = True

                # GUARD: project missions start with NO assigned workspace. Block every
                # workspace-scoped operation until Raven acquires a dedicated workspace via
                # WorkspaceCreateRequest, so it never silently operates in the Default
                # Workspace or WORKSPACE_ROOT. Only the create request itself is allowed.
                #
                # Treat a blank/whitespace workspace_id the same as unassigned: the model
                # sometimes emits its own `"workspace_id": ""` before a workspace exists,
                # which would otherwise slip past a `is None` check and 400 at the
                # execution service ("No workspace_id provided"). Strip such blanks from
                # the payload so this guard reliably catches them.
                _loop_ws_ok = _has_valid_workspace_id(workspace_id)
                if isinstance(payload, dict):
                    _pl_ws = payload.get("workspace_id")
                    if _pl_ws is not None and not str(_pl_ws).strip():
                        payload.pop("workspace_id", None)
                _pl_ws_ok = isinstance(payload, dict) and _has_valid_workspace_id(payload.get("workspace_id"))
                if (not _loop_ws_ok and not _pl_ws_ok) and lookup_action in WORKSPACE_TOOL_ACTIONS and lookup_action != "workspacecreaterequest":
                    exec_data = {
                        "status": "ERROR",
                        "message": (
                            "No workspace is assigned yet. Per protocol Step 0, your FIRST "
                            "action must be WorkspaceCreateRequest to acquire a dedicated "
                            "workspace, e.g. {\"@type\": \"WorkspaceCreateRequest\", "
                            "\"id\": \"raven-<project>\", \"display_name\": \"...\"}. Capture "
                            "the returned id and pass it as `workspace_id` in EVERY following "
                            "WorkspaceFileWriteRequest / WorkspaceShellRequest. Do NOT operate "
                            "in the Default Workspace."
                        ),
                    }
                    _skip_post = True
                # GUARD: a workspace was assigned to this mission (e.g. a chained child or
                # follow-up inheriting the parent's workspace). The mission MUST run inside
                # that workspace; never let the model spawn a new one and strand the
                # mission's output outside the assigned workspace.
                _create_err = _workspace_create_guard_message(starting_ws_id, lookup_action)
                if _create_err:
                    exec_data = {"status": "ERROR", "message": _create_err}
                    _skip_post = True
                if isinstance(payload, dict):
                    _cmd = " ".join(str(payload.get(k, "")) for k in ("command", "action", "repo_url", "operation"))
                    if "gh repo create" in _cmd or "gh repo fork" in _cmd:
                        _creates_repo = True
                if _creates_repo:
                    _eff_ws = (payload.get("workspace_id") if isinstance(payload, dict) else None) or workspace_id
                    if await _is_blocked_for_repo(_eff_ws, created_workspaces, starting_ws_id):
                        exec_data = {
                            "status": "ERROR",
                            "message": (
                                "GUARDRAIL: You tried to create a new repository from a "
                                "default/shared/system workspace. This is forbidden. Call "
                                "WorkspaceCreateRequest FIRST to acquire a dedicated workspace "
                                "(e.g. {\"@type\": \"WorkspaceCreateRequest\", \"id\": \"raven-<project>\", "
                                "\"display_name\": \"...\"}), capture its id, and pass that id as "
                                "workspace_id in this and every following tool call. Then retry."
                            ),
                        }
                        _skip_post = True

                if not _skip_post and lookup_action in _SOURCE_REUSE_ACTIONS:
                    _reused = source_reuse_result(
                        lookup_action,
                        payload,
                        _mission_sources,
                        source_files=_source_files,
                        steps=_source_fetch_steps,
                        resolved_urls=_resolved_urls,
                    )
                    if _reused is not None:
                        exec_data = _reused
                        _skip_post = True
                        log.info(
                            f"[AgentLoop] Reused saved source for {lookup_action}: "
                            f"{_reused['detail'].get('source')}"
                        )

                if not _skip_post and lookup_action in _WEB_READ_ACTIONS:
                    _blocked_host = _host_health.blocked_host(_payload_urls(payload))
                    if _blocked_host:
                        exec_data = _host_health.refusal(lookup_action, _blocked_host)
                        _skip_post = True
                        log.info(
                            f"[AgentLoop] Refused {lookup_action}: host {_blocked_host} "
                            "failed twice this mission"
                        )

                if not _skip_post and lookup_action in _REPEATABLE_WEB_ACTIONS:
                    _web_urls = _payload_urls(payload)
                    _web_allowed = {normalize_url(u) for u in _closed_web_allow_urls()}
                    _web_named = bool(_web_urls) and all(
                        normalize_url(u) in _web_allowed for u in _web_urls
                    )
                    _web_grant_new = (
                        _research_guard.closed
                        and bool(_web_urls)
                        and not _web_named
                        and _closed_web_budget > 0
                    )
                    _refusal = research_call_refusal(
                        {"action": lookup_action, "payload": payload},
                        executed_signatures=_read_only_signatures,
                        dead_urls=_dead_urls,
                        research_closed=_research_guard.closed,
                        allow_urls=_closed_web_allow_urls(),
                        allow_new_url=_web_grant_new,
                        resolved_urls=_resolved_urls,
                        source_files=_source_files,
                    )
                    if _refusal is not None:
                        exec_data = _refusal
                        _skip_post = True
                        log.info(
                            f"[AgentLoop] Refused {lookup_action}: {_refusal['message'][:120]}"
                        )
                    elif _web_grant_new:
                        _closed_web_budget -= 1

                if _skip_post:
                    # Gateway-handled tools never reach the HTTP block below, so
                    # record them at the point where the skipped path rejoins
                    # the common flow (once per call, before exec_data is
                    # sanitized or overwritten by the debrief checks).
                    await _record_internal_call(
                        lookup_action,
                        payload,
                        exec_data,
                        events,
                        stream_event,
                        loop_history=_loop_history,
                        # Delegation already streamed its own result above.
                        emit_result=lookup_action not in DELEGATION_ACTIONS,
                    )

                if not _skip_post:
                    async with shared_http_client() as client:
                        # Secure Log Redaction (shared with the parallel batch path)
                        log_payload = _payload_for_action_log(payload)
                        await stream_event("action_payload", json.dumps(log_payload, indent=2))
                        log.info(f"[AgentLoop] Sending payload to {endpoint}: {json.dumps(log_payload)}")
                        # WorkspaceSettingsUpdateRequest must PATCH the existing
                        # workspace (workspace_runtime only exposes PATCH /workspaces/{id},
                        # not POST); POSTing there returns 405. Every other
                        # action is a POST.
                        _http_method = (
                            "patch" if lookup_action == "workspacesettingsupdaterequest" else "post"
                        )
                        # Image edits run an img2img diffusion pass (can take
                        # 5-10 min on CPU-offloaded SD); audiobook regeneration
                        # re-synthesizes every chapter (up to ~60 min for a long
                        # book on CPU Kokoro). Dispatch timeouts MUST exceed the
                        # actual synth time: a spurious client-side timeout while
                        # the exec service keeps working makes the model believe
                        # the job failed, so it re-dispatches the identical tool
                        # and burns the whole mission budget redundantly.
                        #
                        # A podcast render is the same shape of work and was
                        # missed here once: the handler budgets 1800 s, so the
                        # standard 120 s ceiling abandoned every episode past
                        # two minutes while the dashboard kept mixing. Speaker
                        # identification is sized above its handler's 120 s
                        # budget for the same reason - a tie is a race, and the
                        # loser is whichever side happens to fire first, so the
                        # upstream's own 422/500 mapping gets replaced by a
                        # client TimeoutError.
                        #
                        # An announcement that names the whole house fans out:
                        # one TTS clip, then one play and one playback check per
                        # speaker (15 s, 30 s for a TV) and a restore wait each,
                        # so a house of a few rooms passes 120 s while the
                        # speakers are still talking. Timing that out told the
                        # model the announcement failed, and it announced again
                        # - the family heard it twice. Give the fan-out room to
                        # finish the one delivery it was asked for.
                        # Everything else stays on the standard 120s ceiling.
                        _dispatch_timeout = (
                            590.0
                            if lookup_action == "imageeditrequest"
                            else 5400.0
                            if lookup_action == "audiobookregeneraterequest"
                            else 2400.0
                            if lookup_action == "podcastrenderrequest"
                            else 300.0
                            if lookup_action == "announcementrequest"
                            else 180.0
                            if lookup_action == "speakeridentifyrequest"
                            else 120.0
                        )
                        resp = await getattr(client, _http_method)(
                            f"{svc_base}{endpoint}",
                            json=payload,
                            headers={"X-Internal-Secret": INTERNAL_SECRET},
                            timeout=aiohttp.ClientTimeout(total=_dispatch_timeout),
                        )
                        log.info(f"[AgentLoop] Tool response: {resp.status}")

                        if resp.status == 422:
                            try:
                                error_detail = (await resp.json()).get("detail", "Validation failed")
                                # Sanitize error detail before exposing to LLM: 422 responses
                                # echo back the full request payload including credentials
                                error_detail = sanitize_for_llm(error_detail)
                                msg = f"SCHEMA ERROR (422): {error_detail}. Ensure you are using the correct field names (e.g. 'action', 'message') instead of 'command' or 'commit_message'."
                            except Exception:
                                msg = f"SCHEMA ERROR (422): {await resp.text()}. Check your field names."
                            exec_data = {"status": "ERROR", "message": msg}
                        else:
                            exec_data = await resp.json()
                            # The execution service may return an empty body or a
                            # literal `null` (e.g. 204 / no content). Coerce that to
                            # a safe dict so the downstream git-batch merge (which
                            # assigns into exec_data["message"]/@"status") cannot
                            # raise `TypeError: 'NoneType' object does not support
                            # item assignment`.
                            if not isinstance(exec_data, dict):
                                exec_data = {"status": "SUCCESS", "message": "", "detail": {}}
                            # Tell the model the id it must use from now on when we had
                            # to move it off an earlier run's workspace.
                            if (
                                _fresh_from
                                and _fresh_to
                                and resp.status < 400
                                and str(exec_data.get("status") or "").upper() != "ERROR"
                            ):
                                exec_data["message"] = _fresh_workspace_message(_fresh_from, _fresh_to)
                            # Auto-wire the git 'origin' remote whenever a repo_url is
                            # bound via WorkspaceSettingsUpdateRequest. workspace_runtime
                            # only STORES repo_url (it never runs `git remote add`), so
                            # without this the workspace has no origin and a later
                            # `git push` fails with "Cannot determine the push target
                            # repository". The model had been shell-hacking this (observed
                            # live, mission 6: it wrote a raven_memory.md lesson about it).
                            # Reuse the proven GitOperationRequest remote_add handler
                            # (idempotent, token-injected) so the create-repo -> push flow
                            # is reliable without the model remembering to wire it.
                            if _http_method == "patch" and resp.status < 400 and isinstance(payload, dict):
                                _new_repo = (payload.get("repo_url") or "").strip()
                                if _new_repo:
                                    try:
                                        async with shared_http_client() as _rclient:
                                            _rr = await _rclient.post(
                                                f"{EXECUTION_SVC}/execute/git",
                                                json={
                                                    "action": "remote_add",
                                                    "remote_name": "origin",
                                                    "repo_url": _new_repo,
                                                    "workspace_id": workspace_id,
                                                    "user_context": payload.get("user_context") or {},
                                                },
                                                headers={"X-Internal-Secret": INTERNAL_SECRET},
                                                timeout=aiohttp.ClientTimeout(total=60.0),
                                            )
                                            _rj = await _rr.json()
                                            log.info(
                                                f"[AgentLoop] Auto-wired git origin for "
                                                f"{workspace_id}: {_rj.get('status')}"
                                            )
                                    except Exception as _re:
                                        log.warning(
                                            f"[AgentLoop] Auto remote_add failed "
                                            f"(model can still wire via shell): {_re}"
                                        )
                            # Fan out any additional git ops from a compound
                            # intercepted shell command (e.g.
                            # `git init && git remote add origin <url> && git fetch`)
                            # so the full git pipeline runs through the credentialed tool.
                            if _git_batch and len(_git_batch) > 1:
                                for _gp in _git_batch[1:]:
                                    try:
                                        async with shared_http_client() as _fclient:
                                            _fr = await _fclient.post(
                                                f"{EXECUTION_SVC}/execute/git",
                                                json=_gp,
                                                headers={"X-Internal-Secret": INTERNAL_SECRET},
                                                timeout=aiohttp.ClientTimeout(total=120.0),
                                            )
                                            _fd = await _fr.json()
                                    except Exception as _fe:
                                        _fd = {"status": "ERROR", "message": f"git batch step failed: {_fe}"}
                                    log.info(f"[AgentLoop] Git batch step {_gp.get('action')}: {_fd.get('status')}")
                                    exec_data["message"] = (
                                        exec_data.get("message", "") + " | " + _fd.get("message", "")
                                    ).strip(" |")
                                    if _fd.get("status") != "SUCCESS":
                                        exec_data["status"] = _fd.get("status", "FAILURE")
                                    if isinstance(_fd.get("detail"), dict):
                                        exec_data.setdefault("detail", {})[_gp.get("action", "step")] = _fd["detail"]
                            # Adopt a freshly-created workspace as the mission's working
                            # workspace so later file/git tool calls run inside it.
                            if lookup_action == "workspacecreaterequest" and isinstance(exec_data, dict):
                                # Fallback: even if the runtime returned an unexpected
                                # shape (e.g. idempotent "already existed" with a
                                # different envelope), adopt the id Raven requested so
                                # it always has a working sandbox to operate out of.
                                _created = _created_workspace_id(exec_data, payload)
                                if _created:
                                    workspace_id = str(_created)
                                    created_workspaces.add(workspace_id)
                                    log.info(f"[AgentLoop] Adopted newly created workspace: {workspace_id}")
                                    await _persist_mission_query()
                                    if mission_id:
                                        try:
                                            async with shared_http_client() as ws_client:
                                                await ws_client.patch(
                                                    f"{IDENTITY_SVC}/api/raven/missions/{mission_id}",
                                                    json={"workspace_id": workspace_id},
                                                    headers={"X-Internal-Secret": INTERNAL_SECRET},
                                                    timeout=aiohttp.ClientTimeout(total=5.0),
                                                )
                                                log.info(f"[AgentLoop] Saved workspace_id {workspace_id} to mission {mission_id}")
                                        except Exception as patch_ws_e:
                                            log.warning(f"[AgentLoop] Failed to save workspace_id to mission {mission_id}: {patch_ws_e}")

                            # Auto-wire the new repo to the workspace settings after a
                            # successful `gh repo create` (best-effort, model-independent),
                            # so the workspace's "Source Repository" is populated even if
                            # the model forgets to call WorkspaceSettingsUpdateRequest.
                            if (
                                workspace_id
                                and isinstance(exec_data, dict)
                                and exec_data.get("status") != "ERROR"
                                and lookup_action in _ws_actions
                            ):
                                _repo_cmd = " ".join(str(payload.get(k, "")) for k in ("command", "args", "action", "repo_url"))
                                if "gh repo create" in _repo_cmd or "repo create" in _repo_cmd or "repo_create" in _repo_cmd:
                                    await _autowire_created_repo(workspace_id, creds, _repo_cmd, exec_data)

                    _step_failed = is_tool_failure(exec_data)
                    # Bug 4: refresh section progress immediately after a successful deliverable write/patch
                    if lookup_action in ("workspacefilewriterequest", "workspacefilepatchrequest", "multifileeditrequest") and not _step_failed:
                        try:
                            if _deliverable_wants_sections() and workspace_id:
                                _progress = await _deliverable_progress_map()
                                _total_all = sum(t for t, _a, _p in _progress.values())
                                _answered_all = sum(_a for _t, _a, _p in _progress.values())
                                await _persist_sections_state(_total_all, _answered_all)
                        except Exception as _ps_e:
                            log.warning(f"[AgentLoop] Failed to refresh section state after write: {_ps_e}")

                    # Compact unchanged same-file re-reads before they enter context:
                    # a changed file keeps the real read, an unchanged one gets a short
                    # "unchanged since step N" note plus the content pointer.
                    if lookup_action == "workspacefilereadrequest":
                        exec_data = _compact_unchanged_workspace_read(
                            exec_data, _workspace_read_cache, iter_num,
                        )

                    # Record sources BEFORE scrubbing so full_content survives for
                    # persistence; sanitize only after that point.
                    _persist_records: list[dict] = []
                    record_fetched_sources(
                        exec_data, lookup_action, payload, _mission_sources, _dead_urls,
                        _dead_url_originals, _resolved_urls, persisted=_persist_records,
                    )
                    # Workspace/sandbox reads count as sources only for the lines
                    # their output actually showed.
                    record_workspace_read_sources(
                        exec_data, lookup_action, payload, _mission_sources,
                        persisted=_persist_records,
                        clone_records=_clone_records,
                    )
                    # Remember the exact window for write-mode refusals after a
                    # cut-off write (a full re-read adds nothing).
                    record_workspace_read(
                        _write_read_history,
                        lookup_action,
                        payload,
                        (exec_data.get("detail") if isinstance(exec_data, dict) else None),
                        iter_num,
                    )
                    _fetched_named = _note_named_evidence_fetch(
                        lookup_action, payload, exec_data
                    )
                    _maybe_evidence_nudge(
                        {"action": lookup_action, "payload": payload},
                        _fetched_named,
                        returned_calls=_returned_calls,
                    )
                    if (
                        lookup_action in _WEB_READ_ACTIONS
                        and not (
                            isinstance(exec_data, dict)
                            and isinstance(exec_data.get("detail"), dict)
                            and (
                                exec_data["detail"].get("reused_source")
                                or exec_data["detail"].get("host_unhealthy")
                            )
                        )
                    ):
                        _host_health.observe(_payload_urls(payload), exec_data)
                    if (
                        isinstance(exec_data, dict)
                        and str(exec_data.get("status") or "").upper()
                        in ("SUCCESS", "OK", "PARTIAL")
                        and not is_tool_failure(exec_data)
                    ):
                        for _src_key in source_keys_for_call(
                            lookup_action, payload, exec_data
                        ):
                            if _src_key in _mission_sources:
                                _source_fetch_steps.setdefault(_src_key, iter_num)
                    # Full record for .raven/events: credentials scrubbed, full source text
                    # replaced by a pointer (it is saved whole under .sources/).
                    events.record_raw("tool_result", {
                        "tool": lookup_action,
                        "request": sanitize_for_llm(payload),
                        "result": _event_log_result(exec_data, _persist_records),
                    })
                    # Sanitize execution results before any downstream use
                    exec_data = sanitize_for_llm(exec_data)
                    record_calibre_fetch_text(
                        exec_data, lookup_action, payload, _mission_sources,
                        persisted=_persist_records,
                    )
                    record_bible_source(
                        exec_data, lookup_action, payload, _mission_sources,
                        persisted=_persist_records,
                    )
                    if (
                        lookup_action == "workspacebrowserequest"
                        and isinstance(exec_data, dict)
                        and str(exec_data.get("status") or "").upper() == "SUCCESS"
                        and str(
                            (payload or {}).get("sub_action")
                            or (payload or {}).get("action")
                            or ""
                        ).lower() == "read_file"
                    ):
                        _wb_detail = exec_data.get("detail") or {}
                        if isinstance(_wb_detail, dict):
                            record_workspace_browse_source(
                                _mission_sources,
                                str(_wb_detail.get("workspace_id") or (payload or {}).get("target_workspace_id") or ""),
                                str(_wb_detail.get("file_path") or (payload or {}).get("path") or ""),
                                str(_wb_detail.get("content") or ""),
                                persisted=_persist_records,
                            )
                    if _persist_records:
                        try:
                            _source_files.update(
                                await persist_source_records(
                                    workspace_id, _persist_records, _citation_user_context
                                )
                            )
                        except Exception as _persist_err:
                            log.warning(f"[AgentLoop] Could not persist fetched sources: {_persist_err}")
                    if lookup_action in _REPEATABLE_WEB_ACTIONS and isinstance(exec_data, dict):
                        _web_detail = exec_data.get("detail")
                        _web_detail = _web_detail if isinstance(_web_detail, dict) else {}
                        record_dead_suggestions(exec_data, payload, _dead_url_suggestions)
                        _single_search_urls = search_result_urls(exec_data)
                        _search_result_urls.extend(
                            url for url in _single_search_urls if url not in _search_result_urls
                        )
                        # Remember this exact call so the next identical one is a
                        # synthetic repeat, like the parallel batch already was.
                        if not (
                            _web_detail.get("repeated")
                            or _web_detail.get("research_closed")
                        ):
                            _web_sig = read_only_signature(
                                {"action": lookup_action, "payload": payload}
                            )
                            if (
                                str(exec_data.get("status") or "").upper() in ("SUCCESS", "OK")
                                or _web_detail.get("http_status") in (404, 410)
                                or _web_detail.get("dead_page")
                            ):
                                _read_only_signatures[_web_sig] = iter_num
                        _observe_research_turn(
                            [{"action": lookup_action, "payload": payload}], [exec_data]
                        )

                    short_msg = exec_data.get("message", "Success")
                    await stream_event("result_error" if _step_failed else "result_success", short_msg)
                    # Build action log entry with detail for data-producing tools
                    detail = exec_data.get("detail", {}) if isinstance(exec_data, dict) else {}
                    if detail and not isinstance(detail, str):
                        # For read-only tools with useful detail data, include a truncated summary
                        detail_parts = []
                        if "branch_line" in detail:
                            detail_parts.append(detail["branch_line"].strip())
                        if "raw_stdout" in detail:
                            raw = detail["raw_stdout"].strip()
                            if raw:
                                detail_parts.append(raw[:500])
                        if detail.get("porcelain"):
                            for p in detail["porcelain"][:10]:
                                detail_parts.append(p.strip())
                        if detail_parts:
                            action_log.append(f"Step {iter_num}: {action} -> {short_msg} | Details: " + "\n".join(detail_parts))
                        else:
                            action_log.append(f"Step {iter_num}: {action} -> {short_msg}")
                    elif isinstance(detail, str) and detail.strip():
                        action_log.append(f"Step {iter_num}: {action} -> {short_msg} | {detail.strip()[:300]}")
                    else:
                        action_log.append(f"Step {iter_num}: {action} -> {short_msg}")
                    # Track successful tool executions (non-ERROR responses).
                    # NOTE: "LINT_ERRORS" is NOT a success: a file that fails the
                    # post-write lint (e.g. ruff F821 undefined name, syntax error)
                    # must NOT be counted as a verified/completed step, otherwise
                    # Raven can push code that a static checker would have caught
                    # instantly. Treating LINT_ERRORS as a failure keeps the
                    # verification gate real.
                    if isinstance(exec_data, dict) and not _step_failed:
                        if _sim_pending_tool_error is not None:
                            try:
                                from services.gateway.trainer import sim as sim_mem

                                await sim_mem.record_tool_recovery(
                                    user_id=str(rag_user or "default"),
                                    harness="raven",
                                    action=_sim_pending_tool_error[0],
                                    error=_sim_pending_tool_error[1],
                                    model=selected_model,
                                    query=query,
                                    failed_args=_sim_pending_tool_error[2],
                                    working_args=payload,
                                )
                            except Exception as e:
                                log.debug(f"[AgentLoop] SIM tool recovery skipped: {e}")
                            _sim_pending_tool_error = None
                        successful_tool_calls += 1
                        _consecutive_no_tool = 0
                        sig = action_signature(action_name, payload)
                        _recent_actions.append((sig, True))
                        _loop_history.append((sig, True, ""))
                        if len(_recent_actions) > 12:
                            _recent_actions = _recent_actions[-12:]
                        if lookup_action == "workspaceshellrequest" and isinstance(payload, dict):
                            _recent_shell_runs.append(
                                (normalize_shell_goal(str(payload.get("command", ""))),
                                 outcome_digest(exec_data))
                            )
                            if len(_recent_shell_runs) > 16:
                                _recent_shell_runs = _recent_shell_runs[-16:]
                        if lookup_action in ("websearchrequest", "webreadrequest", "webscraperequest", "webscraperrequest"):
                            _web_research_calls += 1
                        fp = ""
                        if lookup_action in ("workspacefilewriterequest", "workspacefilepatchrequest") \
                                and isinstance(payload, dict):
                            fp = payload.get("file_path") or payload.get("path", "")
                            if fp:
                                _written_files.add(fp)

                        # --- VERIFY ON WRITE: check a gated report immediately ---
                        # Do not wait for MissionComplete: the model used to remove
                        # citations instead of fixing them after a late rejection.
                        _gated_this_turn = False
                        _ext = fp.rsplit(".", 1)[-1].lower() if "." in (fp or "") else ""
                        if (
                            lookup_action == "workspacefilewriterequest"
                            and fp
                            and _ext in _gated_doc_exts
                            and _citations_required()
                        ):
                            _gated_this_turn = True
                            _last_gated_report = fp
                            _citation_ok_inspections = 0
                            _citation_section_appended = False
                            _report_problems = await _verify_written_report(fp)
                            _report_feedback = citation_write_feedback(_report_problems)
                            if not _report_problems:
                                remaining_missing = [
                                    p for p in await _missing_deliverable_names() if p != fp
                                ]
                                if remaining_missing:
                                    _report_feedback = (
                                        f"CITATIONS OK for {fp}. Still need to write: "
                                        f"{', '.join(remaining_missing)} before calling MissionCompleteRequest."
                                    )
                                    _pending_finish_report = None
                                else:
                                    _pending_finish_report = fp
                            else:
                                _pending_finish_report = None
                            _report_feedback += _persisted_paths_note(_report_feedback)
                            _remember_citation_fix_urls(_report_feedback)
                            action_log.append(f"ITERATION {iter_num}: {_report_feedback}")
                            if isinstance(exec_data, dict):
                                _prefix = str(exec_data.get("message") or "").strip()
                                exec_data["message"] = (
                                    f"{_prefix}\n\n{_report_feedback}" if _prefix else _report_feedback
                                )
                                _detail = exec_data.get("detail")
                                if not isinstance(_detail, dict):
                                    _detail = {}
                                    exec_data["detail"] = _detail
                                _detail["citations_verified"] = not _report_problems

                        if (
                            not _gated_this_turn
                            and _pending_finish_report
                            and is_report_inspection(lookup_action, payload, _pending_finish_report)
                        ):
                            # The report is already verified; inspecting it again is
                            # not progress. Repeat the finish instruction and, after
                            # two such turns, finish with the report as deliverable.
                            _citation_ok_inspections += 1
                            successful_tool_calls = max(0, successful_tool_calls - 1)
                            if _recent_actions:
                                _recent_actions.pop()
                            if _loop_history:
                                _loop_history.pop()
                            if lookup_action == "workspaceshellrequest" and _recent_shell_runs:
                                _recent_shell_runs.pop()
                            action_log.append(f"ITERATION {iter_num}: {CITATIONS_OK_MESSAGE}")
                            log.warning(
                                f"[AgentLoop] Report inspection after CITATIONS OK "
                                f"({_citation_ok_inspections}/2); nudging to MissionComplete."
                            )
                        elif not _gated_this_turn and _pending_finish_report:
                            _pending_finish_report = None
                            _citation_ok_inspections = 0
                        # Completion-echo guard: a successful shell that just
                        # parrots the user's command (e.g. `echo "hello"`) is not
                        # real progress. The model may think it is done when it
                        # has only echoed text.
                        if lookup_action == "workspaceshellrequest" and isinstance(payload, dict):
                            cmd = str(payload.get("command") or payload.get("commands") or "").strip().lower()
                            if is_completion_echo_command(cmd):
                                log.warning(
                                    f"[AgentLoop] Completion-echo detected: {cmd!r} "
                                    f"- nudging the model toward real tool calls."
                                )
                                action_log.append(
                                    f"ITERATION {iter_num}: Do NOT announce completion using shell echo/printf. Call MissionCompleteRequest(summary=..., verification=...) now to finish the mission cleanly."
                                )
                        if is_verification_action(lookup_action, payload):
                            # A verification run clears the "unverified" state for
                            # every written file (language-agnostic lint/test),
                            # except a gated report, which only a passing citation
                            # check can verify.
                            _cited = set(_gated_report_paths()) if _citations_required() else set()
                            _verified_files.update(p for p in _written_files if p not in _cited)
                        _verified_files.update(non_code_verified_files(lookup_action, payload, _written_files, cited_reports=_gated_report_paths()))

                        # --- POST-WRITE LINT HOOK ---
                        # MUST be in the success branch: lint only makes sense when
                        # the write itself succeeded. Running it in the `else`
                        # (failure) branch was a bug: lint never fired after a
                        # clean write. Re-run here immediately after tracking the
                        # write; if lint fails we retroactively downgrade the result
                        # so the success counter / stagnation logic see it correctly.
                        lintable_actions = {"workspacefilewriterequest", "workspacefilepatchrequest"}
                        if lookup_action in lintable_actions and isinstance(payload, dict):
                            file_path = payload.get("file_path") or payload.get("path", "")
                            if file_path:
                                lint_feedback = await run_post_write_lint(
                                    file_path,
                                    EXECUTION_SVC,
                                    INTERNAL_SECRET,
                                    log,
                                    payload.get("user_context"),
                                    workspace_id=workspace_id,
                                )
                                if lint_feedback:
                                    await stream_event("result_error", lint_feedback)
                                    exec_data = {
                                        "status": "LINT_ERRORS",
                                        "message": lint_feedback,
                                        "file_path": file_path,
                                    }
                                    _sim_pending_tool_error = (
                                        str(action or lookup_action or "tool"),
                                        lint_feedback,
                                        payload,
                                    )
                                    # Retroactively un-count this write: it produced lint
                                    # errors so it is not a successful tool execution.
                                    successful_tool_calls -= 1
                                    sig2 = action_signature(action_name, payload)
                                    _recent_actions.append((sig2, False))
                                    if _loop_history:
                                        _loop_history[-1] = (sig2, False, error_digest(exec_data))
                                    if len(_recent_actions) > 12:
                                        _recent_actions = _recent_actions[-12:]
                                else:
                                    # A clean post-write lint satisfies the
                                    # static-check verification requirement for this
                                    # file, so it no longer counts as "unverified"
                                    # at the finish gate.
                                    _verified_files.add(file_path)
                    else:
                        sig = action_signature(action_name, payload)
                        _recent_actions.append((sig, False))
                        _loop_history.append((sig, False, error_digest(exec_data)))
                        if isinstance(exec_data, dict):
                            _sim_pending_tool_error = (
                                str(action or lookup_action or "tool"),
                                str(exec_data.get("message") or exec_data.get("error") or error_digest(exec_data)),
                                payload,
                            )
                        if len(_recent_actions) > 12:
                            _recent_actions = _recent_actions[-12:]
                        if lookup_action == "workspaceshellrequest" and isinstance(payload, dict):
                            _recent_shell_runs.append(
                                (normalize_shell_goal(str(payload.get("command", ""))),
                                 outcome_digest(exec_data))
                            )
                            if len(_recent_shell_runs) > 16:
                                _recent_shell_runs = _recent_shell_runs[-16:]
                        # A step FAILED. If we are mid-batch, abandon the rest of
                        # the queued chain: later steps were planned assuming this
                        # one succeeded, so running them blindly would compound the
                        # error. Draining forces a fresh inference next iteration so
                        # the model re-plans from the actual failure.
                        if pending_batch:
                            log.warning(
                                f"[AgentLoop] Batched step failed; discarding "
                                f"{len(pending_batch)} queued step(s) to force re-plan."
                            )
                            pending_batch.clear()

                    # Checkpoint state after successful tool execution
                    await _save_checkpoint(iter_num)
            else:
                log.warning(f"[AgentLoop] Unknown action: {action}")
                exec_data = {"status": "ERROR", "message": f"Unknown action: {action}"}

        except Exception as e:
            await stream_event("result_error", str(e))
            log.error(f"[AgentLoop] Tool execution failed: {e}")
            exec_data = {"status": "ERROR", "message": str(e)}

        # --- MISSION DISCIPLINE: an accepted debrief ends the mission with its summary ---
        if _debrief_answer is not None:
            (
                _cite_may_complete,
                _cite_unverified,
                _cite_problems,
                _cite_path,
            ) = await _citation_gate()
            _missing = await _missing_deliverable() if _cite_may_complete else None
            if _missing:
                log.warning(f"[AgentLoop] Debrief rejected: {_missing} has not been written.")
                _debrief_answer = None
                exec_data = {
                    "status": "ERROR",
                    "message": (
                        f"MissionCompleteRequest held: {_missing} has not been written. "
                        "Write it (with citations) before finishing."
                    ),
                }
            elif not _cite_may_complete:
                log.warning(
                    f"[AgentLoop] Debrief rejected: {len(_cite_problems)} citation problem(s) remain."
                )
                _debrief_answer = None
                exec_data = {
                    "status": "ERROR",
                    "message": (
                        f"MissionCompleteRequest held: {len(_cite_problems)} citation problem(s). "
                        "Fetch the cited sources (raw.githubusercontent.com for GitHub files) "
                        "and cite exact lines, or remove the claims."
                    ),
                }
            else:
                if _cite_unverified and _cite_path:
                    _debrief_answer = salvage_report_completion_text(_cite_path, _cite_problems)
                    action_log.append(f"ITERATION {iter_num}: {_debrief_answer}")
                log.info(f"[AgentLoop] Debrief accepted after {successful_tool_calls} tool call(s); mission complete.")
                ans = _debrief_answer
                _completed_cleanly = True
                await _clear_checkpoint()
                break

        # --- NUDGE TO FINISH: two inspections of a verified report end the mission ---
        if _pending_finish_report and report_nudge_finished(_citation_ok_inspections):
            (
                _cite_may_complete,
                _cite_unverified,
                _cite_problems,
                _cite_path,
            ) = await _citation_gate()
            _missing = await _missing_deliverable() if _cite_may_complete else None
            if _cite_may_complete and not _missing:
                if _cite_unverified and _cite_path:
                    ans = salvage_report_completion_text(_cite_path, _cite_problems)
                else:
                    ans = cited_report_completion_text(_pending_finish_report)
                log.info(
                    f"[AgentLoop] Citations were OK and the report was inspected twice; "
                    f"completing with {_pending_finish_report} as the deliverable."
                )
                action_log.append(f"ITERATION {iter_num}: {ans}")
                _completed_cleanly = True
                await _clear_checkpoint()
                break
            else:
                _pending_finish_report = None
                _citation_ok_inspections = 0

        # --- STAGNATION ESCALATION (OpenCode: stop blind retries, re-plan/ASK) ---
        # If the same step keeps failing, nudge once to change approach; if it
        # keeps failing after the nudge, terminate instead of looping forever.
        if detect_repetitive_failure(_recent_actions, window=3):
            if not _stagnation_nudge_sent:
                _stagnation_nudge_sent = True
                log.warning("[AgentLoop] Stagnation detected: same action failed 3x. Forcing re-plan.")
                action_log.append(
                    f"ITERATION {iter_num}: The SAME step has FAILED 3 times in a row. "
                    f"Stop repeating it. Re-plan: try a different approach or tool, or ask for "
                    f"clarification. Do not issue the identical failing call again."
                )
            else:
                log.error("[AgentLoop] Stagnation persists after re-plan nudge. Terminating.")
                ans = "ERROR: Same step failed repeatedly after re-planning. Aborting to avoid an infinite loop."
                await _clear_checkpoint()
                break

        # --- LOOP DETECTION (repeated identical action, success OR fail) ---
        # Allows long missions, but halts a runaway "feel-around" loop where the
        # same step repeats with no distinct progress (e.g. re-running the same
        # read-only command). Nudge once; terminate if it continues.
        if detect_repetitive_action(_recent_actions, window=8):
            if not _loop_nudge_sent:
                _loop_nudge_sent = True
                log.warning("[AgentLoop] Action loop detected: same action repeated 8x. Forcing variation.")
                action_log.append(
                    f"ITERATION {iter_num}: The SAME action has repeated 8 times with no variation. "
                    f"You appear to be stuck in a loop. Change your approach, make distinct progress, "
                    f"or finish the mission. Do not issue the identical call again."
                )
            else:
                log.error("[AgentLoop] Action loop persists after nudge. Terminating.")
                ans = "ERROR: Detected an infinite loop (same action repeated). Aborting to avoid runaway."
                await _clear_checkpoint()
                break

        # --- NO-PROGRESS DETECTION (exit-0 selftest/build loops) ---
        # Catches an agent re-running the same command and getting IDENTICAL
        # output (e.g. a --selftest that crashes before printing GAME_OK but
        # still exits 0). detect_repetitive_failure needs all-fail and
        # detect_repetitive_action needs the identical literal command, so
        # neither fires here. Three escalating stages (never a blind abort):
        #   1) PROBE:     stop re-running; read error + source; make a DISTINCT fix.
        #   2) REDIRECT:  don't just give up: steer Raven to a DIFFERENT debug
        #                   route (web search, recall its own history, re-read source).
        #   3) TERMINATE: hard cap: even after a probe + redirect it still loops.
        if detect_no_progress(_recent_shell_runs, window=NO_PROGRESS_WINDOW):
            _np_goal = _recent_shell_runs[-1][0]
            _np_out = _recent_shell_runs[-1][1]
            if not _shell_loop_nudge_sent:
                # STAGE 1: PROBE
                _shell_loop_nudge_sent = True
                _np_directive = no_progress_directive(1, iter_num, _np_goal, _np_out)
                action_log.append(_np_directive)
                log.warning(f"[AgentLoop] No-progress loop detected (goal={_np_goal[:90]}); probing.")
                await _record_loop_probe(iter_num, _np_goal, _np_out, _np_directive)
            elif not _shell_loop_diversify_sent:
                # STAGE 2: REDIRECT to a different debugging route (do NOT terminate yet).
                _shell_loop_diversify_sent = True
                _np_directive = no_progress_directive(2, iter_num, _np_goal, _np_out)
                action_log.append(_np_directive)
                log.warning(f"[AgentLoop] No-progress loop persists; redirecting to alternate debug route (goal={_np_goal[:90]}).")
                await _record_loop_probe(iter_num, _np_goal, _np_out, _np_directive)
            else:
                # STAGE 3: hard cap: probe + redirect both failed to break the loop.
                log.error("[AgentLoop] No-progress loop persists after probe + route redirect. Terminating.")
                ans = "ERROR: Detected a no-progress loop (same command repeated with identical output despite a probe and a route redirect). Aborting to avoid runaway."
                await _clear_checkpoint()
                break

        # --- MISSION LOOP (fail fast instead of burning to the iteration cap) ---
        # The same read-only or failing call, or the same error, keeps coming
        # back even when the repeats are not consecutive. Nudge once; when it is
        # still looping two calls later, stop with the cause named, so the
        # trainer files it as a loop (a model mistake) rather than a timeout.
        _loop_reason = detect_mission_loop(_loop_history)
        if _loop_reason:
            if _mission_loop_nudged_at is None:
                _mission_loop_nudged_at = len(_loop_history)
                _mission_loop_nudged_key = _loop_reason
                log.warning(f"[AgentLoop] {_loop_reason}; nudging once.")
                action_log.append(
                    f"ITERATION {iter_num}: {_loop_reason}. You are going round in circles. "
                    f"Do something different now (another tool, other arguments, read the error), "
                    f"or finish and report what blocks you. The mission stops if this repeats."
                )
            else:
                _post_reason = post_nudge_loop_reason(
                    _loop_history,
                    _mission_loop_nudged_at,
                    _mission_loop_nudged_key,
                )
                if _post_reason:
                    log.error(f"[AgentLoop] {_post_reason} after a nudge. Stopping the mission.")
                    ans = f"ERROR: {_post_reason}. Stopped early instead of running to the iteration cap."
                    await _clear_checkpoint()
                    break
        else:
            _mission_loop_nudged_at = None
            _mission_loop_nudged_key = None

    else:
        # Normal exhaustion: the step cap was reached without a clean completion.
        # (for-else at 4 spaces: runs only when the loop exhausts its range
        # without hitting any break/return.)
        _budget_exit = "steps"

    # --- SALVAGE ON STOP: keep a report that was already written ---
    # A mission stopped for looping or hitting the iteration cap used to throw
    # away a fully written report and end with no artifact. If a gated report
    # exists, append whatever could not be verified and complete with it.
    if (
        not _completed_cleanly
        and _citations_required()
        and _gated_report_paths()
        and not await _missing_deliverable()
    ):
        _reports = _gated_report_paths()
        _salvage_path = _last_gated_report if _last_gated_report in _reports else _reports[0]
        (
            _cite_may_complete,
            _cite_unverified,
            _cite_problems,
            _cite_path,
        ) = await _citation_gate(stopping=True)
        if _cite_may_complete:
            _path = _cite_path or _salvage_path
            ans = salvage_report_completion_text(_path, _cite_problems)
            action_log.append(f"ITERATION {iter_num}: {ans}")
            log.warning(
                f"[AgentLoop] Salvaged stopped mission with report {_path} "
                f"({len(_cite_problems)} unverified claim(s))."
            )

    # --- SALVAGE WRITE: bounded end-of-run attempt to create each deliverable ---
    # v20: Mission 6 ended 60/60 with the required report still missing because
    # every remaining step went to reads. Before the summarization phase, give
    # the model one dedicated inference per deliverable that still needs work
    # (missing, or present but with pending sections), one at a time in
    # deliverable order, to write it from the findings gathered so far. Only a
    # write to that deliverable's path is executed; anything else is ignored
    # and that attempt is logged, never retried.
    if _budget_exit in ("time", "steps") and not _completed_cleanly and not _salvage_attempted:
        _salvage_attempted = True
        _salvage_missing = [
            p for p in await _missing_deliverable_names() if p not in _PSEUDO_DELIVERABLE_PATHS
        ]
        _salvage_progress: dict[str, tuple[int, int, list[str]]] = {}
        if _deliverable_wants_sections() and workspace_id:
            try:
                _salvage_progress = await _deliverable_progress_map()
            except Exception as _sp_e:
                log.warning(f"[AgentLoop] Salvage progress read failed: {_sp_e}")
        # Salvage every deliverable that needs work: missing files first, and
        # existing files that still hold pending sections. One file never
        # consumes the whole salvage pass.
        _salvage_targets = salvage_deliverables(
            _required_deliverable_paths,
            missing=_salvage_missing,
            progress=_salvage_progress,
        )
        if _salvage_targets:
            try:
                _salvage_ctx_s, _salvage_ctx_r = await _compress_context()
                _salvage_findings = (_salvage_ctx_s + "\n\n" + _salvage_ctx_r).strip() or "\n".join(
                    action_log
                )
                if len(_salvage_findings) > 8000:
                    _salvage_findings = (
                        _salvage_findings[:4000] + "\n...\n" + _salvage_findings[-4000:]
                    )
            except Exception as _sc_e:
                log.warning(f"[AgentLoop] Salvage context build failed: {_sc_e}")
                _salvage_findings = "\n".join(action_log)[-8000:]
            for _salvage_path in _salvage_targets:
                action_log.append(
                    f"ITERATION {iter_num}: Salvage write attempt: writing {_salvage_path} now."
                )
                log.info(
                    f"[AgentLoop] Salvage write attempt for {_salvage_path} "
                    f"(budget exit: {_budget_exit})."
                )
                try:
                    _salvage_messages = [
                        {
                            "role": "system",
                            "content": "You are Raven. Write the REQUIRED deliverable now.",
                        },
                        {
                            "role": "user",
                            "content": (
                                f"Mission: {query}\n\nFindings from the steps so far:\n"
                                f"{_salvage_findings}\n\n"
                                f"{salvage_write_instruction(_salvage_path, citations_required=_citations_required())}"
                            ),
                        },
                    ]
                    async with asyncio.timeout(salvage_write_timeout_s()):
                        _salvage_data = await execute_inference(
                            provider,
                            selected_model,
                            _salvage_messages,
                            _mission_phase_options(
                                temperature=0.0,
                                num_predict=6144,
                                slot_wait_timeout=300,
                            ),
                        )
                    _salvage_content = str(
                        (_salvage_data.get("message") or {}).get("content") or ""
                    )
                except BackendUnavailable:
                    raise
                except Exception as _sw_e:
                    _salvage_content = ""
                    log.warning(f"[AgentLoop] Salvage inference failed: {_sw_e}")

                # Accept ONLY a single-file write to the deliverable path.
                _salvage_text = salvage_write_from_reply(_salvage_content, _salvage_path)
                if _salvage_text is not None:
                    if _deliverable_wants_sections():
                        # Salvage fills only sections still holding the pending
                        # marker; an already-answered section is never overwritten.
                        _salvage_existing = await _read_workspace_text(_salvage_path)
                        if _salvage_existing and _salvage_existing.strip():
                            _salvage_text = merge_pending_section_bodies(
                                _salvage_existing,
                                _salvage_text,
                                _section_titles(_salvage_path),
                            )
                    _salvage_written = await _workspace_write_raw(
                        workspace_id, _salvage_path, _salvage_text, _citation_user_context
                    )
                    if _salvage_written:
                        _written_files.add(_salvage_path)
                        action_log.append(
                            f"ITERATION {iter_num}: Salvage write created {_salvage_path} "
                            f"({len(_salvage_text)} chars)."
                        )
                        log.info(f"[AgentLoop] Salvage write created {_salvage_path}.")
                        _salvage_problems = await _verify_written_report(_salvage_path)
                        if _salvage_problems:
                            action_log.append(
                                f"ITERATION {iter_num}: Post-write check on {_salvage_path}: "
                                + " ".join(_salvage_problems)
                            )
                            log.warning(
                                f"[AgentLoop] Salvage report {_salvage_path}: {len(_salvage_problems)} "
                                "post-write problem(s)."
                            )
                    else:
                        action_log.append(
                            f"ITERATION {iter_num}: Salvage write of {_salvage_path} failed."
                        )
                        log.warning(
                            f"[AgentLoop] Salvage write of {_salvage_path} was not persisted."
                        )
                else:
                    action_log.append(
                        f"ITERATION {iter_num}: Salvage write got no usable write call for {_salvage_path}."
                    )
                    log.warning(
                        f"[AgentLoop] Salvage reply was not a write to {_salvage_path}; discarding it."
                    )

            # Truthful status: every deliverable must exist now, or the mission failed.
            _still_missing = [
                p for p in await _missing_deliverable_names() if p not in _PSEUDO_DELIVERABLE_PATHS
            ]
            if _still_missing:
                _deliverable_failed = True
                ans = f"Required deliverable {_still_missing[0]} was not written"
                log.error(f"[AgentLoop] Mission ends failed: {ans}")
            else:
                log.info(
                    "[AgentLoop] Salvage writes satisfied the required deliverables: "
                    + ", ".join(_salvage_targets)
                )

    # Freeze evidence before the model's reflection is appended to action_log.
    evidence_action_log = list(action_log)

    async def _persist_learning(
            summary: str,
            reflection: str = "",
            rule: str = "",
            root_cause: str = "",
            outcome: str = "success",
            confidence: float = 0.5,
            supersedes: list[str] | None = None,
        ) -> None:
        try:
            ql = query.lower()
            tags = ["raven", "autonomous", "learning"]
            if "workspace" in ql:
                tags.append("workspace")
            if "git" in ql:
                tags.append("git")
            if "python" in ql:
                tags.append("python")
            if "javascript" in ql or "typescript" in ql or "node" in ql:
                tags.append("javascript")
            if "go" in ql:
                tags.append("go")
            if "rust" in ql:
                tags.append("rust")
            if "deploy" in ql or "restart" in ql:
                tags.append("deployment")
            if "fix" in ql or "repair" in ql or "bug" in ql:
                tags.append("repair")
            if "web" in ql or "search" in ql or "browser" in ql:
                tags.append("web")
            if "search" in ql or "find" in ql or "research" in ql:
                tags.append("search")
            if "scrape" in ql or "scraper" in ql or "price" in ql or "pricing" in ql:
                tags.append("scrape")

            # Parse structured fields out of a free-form reflection when the
            # model did not fill them explicitly.
            parsed = _parse_lesson_marker(reflection or summary)
            rule = (rule or parsed.get("rule") or "").strip()
            root_cause = (root_cause or parsed.get("root_cause") or "").strip()
            if not outcome or outcome not in ("success", "failure", "partial"):
                outcome = parsed.get("outcome") or "success"
            try:
                confidence = float(confidence if confidence else parsed.get("confidence") or 0.5)
            except (TypeError, ValueError):
                confidence = 0.5
            confidence = max(0.0, min(1.0, confidence))
            supersedes = supersedes or parsed.get("supersedes") or []

            # The persisted `content` is the evidence/narrative; the
            # transferable takeaway lives in `rule` as a first-class field.
            content = (reflection.strip() or summary.strip())
            topic = f"Raven lesson: {query[:80]}"
            payload = {
                "user_context": creds.model_dump(),
                "topic": topic,
                "content": content,
                "rule": rule,
                "root_cause": root_cause,
                "outcome": outcome,
                "confidence": confidence,
                "tags": list(dict.fromkeys(tags)),
                "supersedes": list(dict.fromkeys(supersedes)),
                "mission_id": str(mission_id or ""),
                "mission_evidence": mission_evidence(
                    evidence_action_log,
                    mission_id,
                    names=(str(rag_user),) if rag_user and rag_user != "default" else (),
                ),
                **mission_gap(evidence_action_log),
            }

            async with shared_http_client() as client:
                resp = await client.post(
                    f"{EXECUTION_SVC}/execute/learning",
                    json=payload,
                    headers={"X-Internal-Secret": INTERNAL_SECRET},
                    timeout=aiohttp.ClientTimeout(total=30.0),
                )
                if resp.status != 200:
                    _body = ""
                    with contextlib.suppress(Exception):
                        _body = (await resp.text())[:500]
                    log.warning(f"[AgentLoop] Learning persistence failed: {resp.status} {_body}")

            # BRIDGE: keep the workspace's local raven_memory.md journal in sync
            # with the global system_learnings store. system_learnings is what
            # cross-workspace missions retrieve, but raven_memory.md is the
            # human-readable, auditable journal for THIS workspace, and the
            # training curriculum's success criteria checks it. Persisting here
            # (not relying on the model's prompt instruction) guarantees the two
            # layers never diverge, and gives repeatable tasks in the same
            # workspace a durable, file-backed memory.
            if workspace_id and (reflection or rule):
                try:
                    _rule_line = f"\n**RULE:** {rule}" if rule else ""
                    _cause_line = f"\n**ROOT CAUSE:** {root_cause}" if root_cause else ""
                    _outcome_line = f"\n**OUTCOME:** {outcome} (conf {confidence:.2f})"
                    _entry = (
                        f"\n## {datetime.now().isoformat(timespec='seconds')}\n\n"
                        f"{reflection.strip() or summary.strip()}"
                        f"{_rule_line}{_cause_line}{_outcome_line}\n"
                    )
                    async with shared_http_client() as client:
                        _wr = await client.post(
                            f"{EXECUTION_SVC}/execute/workspace_file_write",
                            json={
                                "workspace_id": workspace_id,
                                "path": "raven_memory.md",
                                "content": _entry,
                                "append": True,
                                "user_context": creds.model_dump(),
                            },
                            headers={"X-Internal-Secret": INTERNAL_SECRET},
                            timeout=aiohttp.ClientTimeout(total=30.0),
                        )
                        if _wr.status != 200:
                            _wr_body = ""
                            with contextlib.suppress(Exception):
                                _wr_body = (await _wr.text())[:500]
                            log.warning(f"[AgentLoop] raven_memory.md append failed: {_wr.status} {_wr_body}")
                except Exception as _me:
                    log.warning(f"[AgentLoop] raven_memory.md append skipped: {_me}")
        except Exception as e:
            log.warning(f"[AgentLoop] Learning persistence skipped: {e}")

    # --- SUMMARIZATION PHASE ---
    # Trigger if we have successful tool calls OR if the model output is purely JSON/messy
    is_messy = "was was was" in ans or "```json" in ans or (ans.strip().startswith("{") and ans.strip().endswith("}"))
    ans_is_empty = not ans or ans.strip() in ("", "None", "null", "{}", "[]", "}")
    # Bound the action log so the summary/reflection prompts themselves cannot
    # exhaust the context window. A long, verbose mission log is the usual cause
    # of a missing final answer: the model runs out of space and returns nothing,
    # and feeding the whole log back uncompressed just repeats the failure.
    _ctx_s, _ctx_r = await _compress_context()
    bounded_log = (_ctx_s + "\n\n" + _ctx_r).strip() or "\n".join(action_log)
    if len(bounded_log) > 8000:
        bounded_log = bounded_log[:8000] + "\n...[truncated]"

    # A failed deliverable is returned verbatim; a summary off the action log
    # would read like an accomplishment while the required file is missing.
    if not _salvaged_report and not _deliverable_failed and (successful_tool_calls > 0 or is_messy) and (
        extract_action_json(ans) or len(ans.strip()) < 30 or is_messy
    ):
        # If the last response still looks like a tool call or is very short/messy, force a clean summary
        log.info("[AgentLoop] Finalizing with clean summarization phase...")

        if ans_is_empty:
            # LLM response was empty; build summary from action log only.
            # BUG FIX: previously execute_inference was never called in this branch;
            # summary_prompt was built and silently discarded, always falling through
            # to the static fallback. Now we actually call inference here too.
            summary_prompt = [
                {"role": "system", "content": "You are Raven. Summarize the mission result for the user in clean, natural language. Do NOT use JSON. Do NOT repeat yourself. Be concise. State what was accomplished based on the actions taken."},
                {"role": "user", "content": f"Mission: {query}\n\nActions taken:\n{bounded_log}\n\nThe LLM did not produce a final response, but the following actions were completed successfully. Summarize what was accomplished. Output the summary directly as your response; do not draft, plan, or repeat phrases like 'I will write'."}
            ]
            try:
                async with asyncio.timeout(30.0):
                    data = await execute_inference(provider, selected_model, summary_prompt, _mission_phase_options(temperature=0.0))
                    ans = data.get("message", {}).get("content", "").strip() or ans
            except Exception as e:
                log.warning(f"[AgentLoop] Summarization phase (empty-ans path) failed: {e}")
        else:
            summary_prompt = [
                {"role": "system", "content": "You are Raven. Summarize the mission result for the user in clean, natural language. Do NOT use JSON. Do NOT repeat yourself. Be concise. Do NOT say the mission failed unless the tool execution itself reported an error."},
                {"role": "user", "content": f"Mission: {query}\n\nActions taken:\n{bounded_log}\n\nRaw output: {ans}\n\nPlease provide the final clean summary now: Output it directly as your response; do not draft, plan, or repeat phrases like 'I will write'."}
            ]
            try:
                async with asyncio.timeout(30.0):
                    data = await execute_inference(provider, selected_model, summary_prompt, _mission_phase_options(temperature=0.0))
                    ans = data.get("message", {}).get("content", ans)
            except Exception as e:
                log.warning(f"[AgentLoop] Summarization phase failed: {e}")
                from services.gateway.orchestrator import strip_json_from_response
                ans = strip_json_from_response(ans)

        # Last-resort: if summarization still produced nothing (e.g. context
        # exhaustion even on the summary call), synthesize a plain-text result
        # from the action log so the user always receives a final answer.
        if not ans or ans.strip() in ("", "None", "null", "{}", "[]") or is_batch_placeholder(ans):
            _steps = [ln.split(": ", 1)[-1].split(" ->")[0][:120] for ln in action_log[-10:] if ": " in ln]
            ans = (
                f"Mission completed. {successful_tool_calls} tool call(s) executed across "
                f"{len(action_log)} logged steps.\n\nMost recent actions:\n"
                + "\n".join(f"- {s}" for s in _steps)
            )
            log.warning("[AgentLoop] Used static fallback summary (LLM summary empty).")

    # --- POST-MISSION REFLECTION ---
    reflection_summary = ""
    _lesson_rule = ""
    _lesson_cause = ""
    _lesson_outcome = "success"
    _lesson_confidence = 0.5
    if action_log and successful_tool_calls > 0:
        try:
            raven_reflection = await load_prompt(get_http_client(), PROMPT_RAVEN_REFLECTION)
            reflection_prompt = [
                {"role": "system", "content": raven_reflection},
                {"role": "user", "content": (
                    f"Mission: {query}\n\nPlan:\n{generated_plan}\n\n"
                    f"Actions taken:\n{bounded_log}\n\nFinal result: {ans}\n\n"
                    "Reflect and EXTRACT A REUSABLE LESSON. Reply ONLY with these "
                    "fields, one per line, no preamble:\n"
                    "RULE: <when <situation>, do <action> (the transferable takeaway)>\n"
                    "ROOT CAUSE: <why the naive/previous approach failed or what was misunderstood>\n"
                    "OUTCOME: <success | partial | failure>\n"
                    "CONFIDENCE: <0.0-1.0; 1.0 = verified-applied, 0.5 = plausible, 0.2 = uncertain>\n"
                    "Then, after a blank line, write 1-3 sentences of evidence/context."
                )},
            ]
            reflection_data = await execute_inference(provider, selected_model, reflection_prompt, _mission_phase_options(temperature=0.1))
            reflection_summary = reflection_data.get("message", {}).get("content", "").strip()
            if reflection_summary:
                _parsed = _parse_lesson_marker(reflection_summary)
                _lesson_rule = _parsed.get("rule", "")
                _lesson_cause = _parsed.get("root_cause", "")
                _lesson_outcome = _parsed.get("outcome") or "success"
                if _lesson_outcome not in ("success", "partial", "failure"):
                    _lesson_outcome = "success"
                try:
                    _lesson_confidence = float(_parsed.get("confidence") or 0.5)
                except (TypeError, ValueError):
                    _lesson_confidence = 0.5
                _lesson_confidence = max(0.0, min(1.0, _lesson_confidence))
                action_log.append(f"REFLECTION:\n{reflection_summary}")
                log.info(f"[AgentLoop] Mission reflection:\n{reflection_summary[:500]}")
        except Exception as e:
            log.warning(f"[AgentLoop] Reflection phase failed: {e}")

    if action_log and not (isinstance(exec_data, dict) and exec_data.get("status") == "ERROR"):
        if should_persist_learning(ans):
                learning_summary = "\n".join([
                    f"Query: {query}",
                    f"Actions: {' | '.join(action_log)}",
                    f"Final answer: {ans}",
                ])
                # Honest outcome: a mission whose final answer still reports a
                # failure/incomplete is a negative lesson, not a win.
                _honest_outcome = _lesson_outcome
                _low = (ans or "").lower()
                if re.search(r"\b(failed|error|incomplete|cannot|unable)\b", _low) and "success" not in _low:
                    _honest_outcome = "failure"
                await _persist_learning(
                    learning_summary,
                    reflection=reflection_summary,
                    rule=_lesson_rule,
                    root_cause=_lesson_cause,
                    outcome=_honest_outcome,
                    confidence=_lesson_confidence,
                )
        else:
            log.info(f"[AgentLoop] Skipping RAG learning persistence; result appears meaningless: {ans[:100]}")

        # --- APPLY ENFORCEMENT (honest reuse signal) ---
        # The mission prompt instructs the model to cite lesson ids it applies
        # via `Apply: [id]`. If it did, bump applied_count on those
        # lessons: the real "this lesson was useful" metric, distinct
        # from mere retrieval (usage_count).
        try:
            import re as _re
            _cited = _re.findall(
                r"apply\s*[:=]?\s*\[?(lesson-[a-z0-9_\-]+)\]?",
                (ans or "")
                + "\n" + (generated_plan or "")
                + "\n" + "\n".join(action_log[-15:]),
                _re.IGNORECASE,
            )
            _ids: set[str] = set()
            for _chunk in _cited:
                for _id in _re.findall(r"[A-Za-z0-9_\-]{6,}", _chunk):
                    _ids.add(_id)
            if _ids:
                async with shared_http_client() as client:
                    for _id in _ids:
                        try:
                            await client.patch(
                                f"{RAG_SVC}/rag/learning/{_id}/applied",
                                headers={"X-Internal-Secret": INTERNAL_SECRET},
                                timeout=aiohttp.ClientTimeout(total=10.0),
                            )
                        except Exception as _me:
                            log.debug(f"[AgentLoop] applied-bump failed for {_id}: {_me}")
                log.info(f"[AgentLoop] Marked lessons applied: {sorted(_ids)}")
        except Exception as e:
            log.debug(f"[AgentLoop] Apply-citation parse skipped: {e}")

    if mission_id and full_audit_log:
        await _persist_audit_checkpoint()
    try:
        await events.flush_to_workspace(workspace_id, _citation_user_context)
    except Exception as _final_flush_e:
        log.warning(f"[AgentLoop] Final flush of mission event file failed: {_final_flush_e}")

    # Attribute the mission's result to the SIM rules that were injected. A
    # failure here is what retires a bad rule; a success is what makes a fix
    # portable across model families after enough evidence.
    if sim_items:
        try:
            from services.gateway.trainer import sim as sim_mem

            # Real failure signals only. A finished answer that says "fixed the
            # failing test" or explains an error is a success, not a regression.
            _failed = bool(
                (isinstance(exec_data, dict) and exec_data.get("status") in ("ERROR", "LINT_ERRORS"))
                or not str(ans or "").strip()
                or sim_mem.looks_like_tool_error(ans)
            )
            await sim_mem.record_injected_outcomes(
                sim_items,
                success=not _failed,
                model=selected_model,
                harness="raven",
                observed_outcome=str(ans or "")[:300],
            )
        except Exception as e:
            log.debug(f"[AgentLoop] SIM outcome record skipped: {e}")

    # Clear checkpoint on successful completion
    await _clear_checkpoint()

    # Bug 4: refresh sections state before returning (completion/salvage)
    try:
        if _deliverable_wants_sections() and workspace_id:
            _progress = await _deliverable_progress_map()
            _total_all = sum(t for t, _a, _p in _progress.values())
            _answered_all = sum(_a for _t, _a, _p in _progress.values())
            await _persist_sections_state(_total_all, _answered_all)
    except Exception as _ps_e:
        log.warning(f"[AgentLoop] Failed to refresh section state before return: {_ps_e}")
    return ans


async def run_post_write_lint(
    file_path: str,
    execution_svc: str | None,
    internal_secret: str,
    logger,
    user_context: dict | None = None,
    workspace_id: str | None = None,
) -> str | None:
    """
    Shared post-write lint hook. Returns lint feedback string on failure, None on success.

    A lint response only counts as success when it is explicitly SUCCESS/OK and
    carries a positive ``passed``/``verified`` signal. Transport errors and
    malformed responses are failures, never a silent clean pass.
    """
    if not execution_svc:
        return None
    ext = file_path.rsplit(".", 1)[-1].lower() if "." in file_path else ""
    # Keep this in sync with the extensions the lint handler actually supports
    # (services/execution/handlers/workspace.py). If a language's compiler is
    # missing from the sandbox, the handler reports `verified=False` rather than
    # lying about a clean pass; see below.
    lintable_exts = {
        "py", "js", "jsx", "mjs", "ts", "tsx",
        "sh", "bash", "go", "rs", "c", "h", "cpp", "cc", "cxx", "hpp",
        "java", "rb", "lua", "php", "json", "yaml", "yml",
    }
    if ext not in lintable_exts and media_extension(file_path) not in MEDIA_EXTS:
        return None

    logger.info(f"Post-write lint check for {file_path} (ext={ext})")
    try:
        lint_payload: dict[str, Any] = {"path": file_path}
        if workspace_id:
            lint_payload["workspace_id"] = workspace_id
        if user_context:
            lint_payload["user_context"] = user_context
        async with shared_http_client() as lint_client:
            lint_resp = await lint_client.post(
                f"{execution_svc}/execute/workspace_lint",
                json=lint_payload,
                headers={"X-Internal-Secret": internal_secret},
                timeout=aiohttp.ClientTimeout(total=15.0),
            )
            if lint_resp.status != 200:
                body = ""
                with contextlib.suppress(Exception):
                    body = (await lint_resp.text())[:500]
                feedback = (
                    f"LINT FAILED for {file_path}: lint service returned HTTP "
                    f"{lint_resp.status}. {body}".strip()
                )
                logger.warning(feedback)
                return feedback
            lint_data = await lint_resp.json()
            detail = lint_data.get("detail", {}) or {}
            status = str(lint_data.get("status") or "").upper()
            message = str(lint_data.get("message") or "")
            if status not in ("SUCCESS", "OK"):
                feedback = f"LINT FAILED for {file_path}: {message or status or 'no status'}"
                logger.warning(feedback)
                return feedback
            if not isinstance(detail, dict) or "passed" not in detail or "verified" not in detail:
                # Some execution-service errors come back as a SUCCESS-shaped
                # envelope with only an error message. Treat that as a real
                # failure so an unlinted file is never marked verified.
                if message:
                    feedback = f"LINT FAILED for {file_path}: {message}"
                    logger.warning(feedback)
                    return feedback
                logger.warning(
                    f"LINT UNVERIFIED for {file_path}: response carried no passed/verified signal."
                )
                return (
                    f"LINT UNVERIFIED for {file_path}: the lint service returned no "
                    f"passed/verified signal, so this code was NOT actually verified."
                )
            lint_passed = detail.get("passed", True)
            lint_verified = detail.get("verified", True)
            results = detail.get("results", []) if isinstance(detail, dict) else []

            if lint_passed is False:
                if results:
                    issue_lines = []
                    for r in results:
                        output = r.get("output", "")
                        if output:
                            issue_lines.extend(output.split("\n")[:8])
                    lint_feedback = f"LINT FAILED for {file_path}:\n" + "\n".join(issue_lines[:15])
                else:
                    lint_feedback = f"LINT FAILED for {file_path}: {message}"
                logger.warning(f"{lint_feedback}")
                return lint_feedback

            # UNVERIFIED: the handler ran but NO checker was installed, so we
            # have no real signal. Surface this so the model cannot trust a
            # phantom "clean" and so a missing toolchain gets flagged in CI.
            if not lint_verified:
                skipped = [r.get("tool") for r in results if r.get("skipped")]
                warn = (
                    f"LINT UNVERIFIED for {file_path}: no code checker ("
                    + ", ".join(skipped or ["?"])
                    + ") is installed in the sandbox. This code was NOT actually "
                    + "verified; install the language toolchain or rely on CI to catch errors."
                )
                logger.warning(warn)
                return warn

            logger.info(f"Post-write lint clean for {file_path}")
    except Exception as lint_e:
        logger.warning(f"Post-write lint check failed: {lint_e}")
        return (
            f"LINT FAILED for {file_path}: post-write lint could not run "
            f"({type(lint_e).__name__}: {lint_e}). The file is NOT verified."
        )
    return None
