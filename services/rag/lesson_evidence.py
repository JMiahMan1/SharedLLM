"""Pure helpers for evidence-backed Raven lesson lifecycle decisions."""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any

LESSON_ACTIVE = "active"
LESSON_CANDIDATE = "candidate"
LESSON_REVIEW = "review"
LESSON_REJECTED = "rejected"
LESSON_STATUSES = {LESSON_ACTIVE, LESSON_CANDIDATE, LESSON_REVIEW, LESSON_REJECTED}

# Similarity is computed locally by the existing vector-store adapter.
LESSON_GAP_SIMILARITY_THRESHOLD = 0.82
EVIDENCE_CONFIDENCE_BASE = 0.2
EVIDENCE_CONFIDENCE_STEP = 0.2
EVIDENCE_CONFIDENCE_MAX = 0.95
MAX_EVIDENCE_QUOTES = 3
MAX_EVIDENCE_QUOTE_CHARS = 300
REVIEW_MIN_FAILED_MISSIONS = 3
REVIEW_FAILURE_RATE_THRESHOLD = 0.6


def is_protocol(metadata: dict[str, Any]) -> bool:
    return "protocol" in (metadata.get("tags") or [])


def is_reflection_lesson(metadata: dict[str, Any]) -> bool:
    return metadata.get("type") == "learning" and not is_protocol(metadata)


def lesson_status(metadata: dict[str, Any]) -> str:
    """Only an explicit status gates a reflection; legacy lessons stay live.

    Reflections written before the evidence gate carry no ``status`` and were
    all live lessons. Flipping them on read would take the whole store out of
    retrieval at deploy time, ahead of the migration's dry-run/backup review.
    New reflections are written with an explicit ``candidate`` status instead.
    """
    if not is_reflection_lesson(metadata):
        return LESSON_ACTIVE
    status = str(metadata.get("status") or "").lower()
    return status if status in LESSON_STATUSES else LESSON_ACTIVE


def clean_evidence(entries: Any, mission_id: str = "") -> list[dict[str, Any]]:
    """Bound and de-duplicate evidence without changing the scrubbed quote text."""
    if not isinstance(entries, list):
        entries = []
    merged: list[dict[str, Any]] = []
    by_mission: dict[str, dict[str, Any]] = {}
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        mid = str(entry.get("mission_id") or mission_id or "").strip()
        if not mid:
            continue
        quotes = entry.get("quotes")
        if not isinstance(quotes, list):
            quotes = []
        clean_quotes: list[str] = []
        for quote in quotes:
            if not isinstance(quote, str) or not quote.strip():
                continue
            value = quote[:MAX_EVIDENCE_QUOTE_CHARS]
            if value not in clean_quotes:
                clean_quotes.append(value)
            if len(clean_quotes) >= MAX_EVIDENCE_QUOTES:
                break
        if mid not in by_mission:
            item = {"mission_id": mid, "quotes": clean_quotes}
            by_mission[mid] = item
            merged.append(item)
        else:
            existing = by_mission[mid]["quotes"]
            for quote in clean_quotes:
                if quote not in existing and len(existing) < MAX_EVIDENCE_QUOTES:
                    existing.append(quote)
    return merged


def evidence_mission_count(metadata: dict[str, Any]) -> int:
    return len({e["mission_id"] for e in clean_evidence(metadata.get("evidence"))})


def evidence_confidence(metadata: dict[str, Any]) -> float:
    count = evidence_mission_count(metadata)
    if count >= 1:
        return min(
            EVIDENCE_CONFIDENCE_MAX,
            EVIDENCE_CONFIDENCE_BASE + EVIDENCE_CONFIDENCE_STEP * (count - 1),
        )
    # No evidence has been gathered yet: keep the lesson's existing rating
    # rather than collapsing it to zero (a legacy reflection may carry one).
    try:
        return float(metadata.get("confidence", 0.0) or 0.0)
    except (TypeError, ValueError):
        return 0.0


def normalized_gap_key(metadata: dict[str, Any]) -> str:
    explicit = str(metadata.get("gap_key") or "").strip()
    if explicit:
        return explicit
    kind = str(metadata.get("gap_kind") or "").strip().lower()
    tool = str(metadata.get("gap_tool") or "").strip().lower()
    shape = re.sub(r"\s+", " ", str(metadata.get("error_shape") or "").strip().lower())[:100]
    if not kind and not tool and not shape:
        return ""
    raw = kind + "\0" + tool + "\0" + shape
    return "gap-" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def sync_compact_content(content: str, metadata: dict[str, Any]) -> str:
    """Keep the legacy compact JSON fields consistent; evidence lives in metadata."""
    try:
        value = json.loads(content)
    except (TypeError, ValueError):
        return content
    if not isinstance(value, dict):
        return content
    for key in ("id", "status", "gap_key", "confidence"):
        if key in metadata:
            value[key] = metadata[key]
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def exact_duplicate_key(content: str, metadata: dict[str, Any]) -> str:
    rule = str(metadata.get("rule") or "").strip()
    if not rule:
        try:
            parsed = json.loads(content)
            rule = str(parsed.get("rule") or "") if isinstance(parsed, dict) else ""
        except (TypeError, ValueError):
            rule = ""
    normalized = re.sub(r"\s+", " ", rule or content).strip().lower()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()
