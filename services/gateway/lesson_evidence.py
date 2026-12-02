"""Gateway-side rendering and action-log evidence for Raven lessons."""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from services.gateway.trainer.teacher_scrub import ScrubConfig, scrub_text

MAX_MISSION_EVIDENCE_QUOTES = 3
MAX_MISSION_EVIDENCE_QUOTE_CHARS = 300
_INJECTED_ID = re.compile(
    r"^\s*-\s+\[((?:lesson-[A-Za-z0-9_-]+)|(?:[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}))\]",
    re.MULTILINE,
)
_TOOL_ERROR = re.compile(r"\b(error|failed|failure|exception|traceback|invalid|not found|denied)\b", re.I)
_STEP = re.compile(r"^Step\s+\d+:\s*([^:]+?)\s*->\s*(.*)$", re.I | re.S)


def mission_evidence(
    action_log: list[str], mission_id: str | int | None, *, names: tuple[str, ...] = ()
) -> list[dict[str, Any]]:
    """Select original action-log lines and scrub them before they leave the gateway."""
    mid = str(mission_id or "").strip()
    if not mid:
        return []
    config = ScrubConfig(names=names, names_loaded=bool(names))
    quotes: list[str] = []
    for entry in action_log:
        for line in str(entry).splitlines():
            line = line.strip()
            if not line or line.startswith(("PLAN GENERATED:", "REFLECTION:")):
                continue
            scrubbed = scrub_text(line, config).strip()
            if scrubbed and scrubbed not in quotes:
                quotes.append(scrubbed[:MAX_MISSION_EVIDENCE_QUOTE_CHARS])
            if len(quotes) >= MAX_MISSION_EVIDENCE_QUOTES:
                return [{"mission_id": mid, "quotes": quotes}]
    return [{"mission_id": mid, "quotes": quotes}] if quotes else []


def _error_shape(text: str) -> str:
    text = re.sub(r"[\w.-]*/[\w./-]*|\b[\w-]+\.[A-Za-z0-9]{1,5}\b", "P", text or "")
    text = re.sub(r"\d+", "N", text)
    text = re.sub(r"['\"`][^'\"`]{1,80}['\"`]", "'X'", text)
    return re.sub(r"\s+", " ", text).strip()[:100]


def mission_gap(action_log: list[str]) -> dict[str, str]:
    """Return a stable kind/tool/error-shape key when a tool error supplies one."""
    for entry in reversed(action_log):
        for line in reversed(str(entry).splitlines()):
            match = _STEP.match(line.strip())
            if not match or not _TOOL_ERROR.search(match.group(2)):
                continue
            kind = "tool_error"
            tool = match.group(1).strip().lower()
            shape = _error_shape(match.group(2))
            raw = kind + "\0" + tool + "\0" + shape
            return {
                "gap_kind": kind,
                "gap_tool": tool,
                "error_shape": shape,
                "gap_key": "gap-" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16],
            }
    return {"gap_kind": "", "gap_tool": "", "error_shape": "", "gap_key": ""}


def injected_lesson_ids(*prompt_parts: str) -> list[str]:
    """Only rendered lesson bullets count; Apply examples and citations do not."""
    ids: list[str] = []
    for part in prompt_parts:
        for lesson_id in _INJECTED_ID.findall(part or ""):
            if lesson_id not in ids:
                ids.append(lesson_id)
    return ids


def lesson_hit_fields(hit: dict[str, Any]) -> dict[str, Any] | None:
    """Normalize a real RAG hit and fail closed for non-active reflections."""
    metadata = hit.get("metadata") if isinstance(hit.get("metadata"), dict) else {}
    content = hit.get("content") or ""
    parsed: dict[str, Any] = {}
    if isinstance(content, dict):
        parsed = dict(content)
    elif isinstance(content, str) and content.strip().startswith("{"):
        try:
            value = json.loads(content)
            if isinstance(value, dict):
                parsed = value
        except (TypeError, ValueError):
            parsed = {}
    fields = dict(parsed)
    fields.update(metadata)
    tags = fields.get("tags") or []
    reflection = fields.get("type") == "learning" and "protocol" not in tags
    status = str(fields.get("status") or "").lower()
    if status in {"candidate", "review", "rejected"}:
        return None
    if reflection and status != "active":
        return None
    lesson_id = str(fields.get("id") or hit.get("id") or "").strip()
    rule = str(fields.get("rule") or ("" if parsed else content) or "").strip()
    if not lesson_id or not rule:
        return None
    return {
        "id": lesson_id,
        "rule": rule.split("\n")[0].strip(),
        "outcome": str(fields.get("outcome") or ""),
        "confidence": fields.get("confidence"),
    }


def render_lesson_hit(hit: dict[str, Any], *, max_rule_chars: int | None = None) -> str:
    fields = lesson_hit_fields(hit)
    if not fields:
        return ""
    rule = fields["rule"]
    if max_rule_chars and len(rule) > max_rule_chars:
        rule = rule[: max_rule_chars - 3] + "..."
    outcome = f"[{fields['outcome']}]" if fields["outcome"] else ""
    confidence = fields["confidence"]
    conf = f" (conf {confidence:.2f})" if isinstance(confidence, (int, float)) else ""
    return f"- [{fields['id']}]{outcome}{conf} {rule}"
