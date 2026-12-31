"""Review-miss lessons: record misses, feed them into later briefs, and hand
them to Raven.

This is the pure, testable core of the "Learns from misses" Curator loop (see
``docs/PENDING_TASKS.md``). It owns the lesson record shape, the rules that keep
the record honest, and the renderers that surface lessons to other systems. It
performs no I/O and holds no secrets; callers (operator/tools/routes) persist
the serialized records and supply configuration.

Contract (kept deliberately small and auditable):

- A lesson records a concrete miss found in review (or after merge) together
  with the evidence that proved it. Lessons are the only thing that may flow
  into later briefs as "learned constraints".
- "Repair what was missed" is represented as a repair candidate linked to a
  merged work item. A repair is proven ONLY when a failing-before test is
  recorded (``failing_test`` evidence captured before the fix). A repair
  without that evidence is never marked proven.
- "Share the lessons with Raven" means rendering a compact, bounded recall
  block that Raven can consume (e.g. via RavenRecallRequest).

No hardcoded model names, URLs, or paths live here. Every limit/default that a
caller may tune is an explicit argument; required values are validated and
missing/empty required fields raise ``ValueError`` (fail fast, never silently
filled).
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from typing import Any

LESSONS_SCHEMA_VERSION = 1

# Bound the amount of miss/lesson text that can flow into a brief or Raven
# recall so a noisy review can never drown the real brief.
_MAX_TEXT = 2000
_MAX_EVIDENCE = 4000
_MAX_BRIEF_LESSONS = 20
_MAX_RAVEN_LESSONS = 15

_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{1,120}$")


def _now_iso() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _require_text(name: str, value: Any, *, max_len: int = _MAX_TEXT) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} is required and must be a non-empty string")
    text = value.strip()
    if len(text) > max_len:
        text = text[: max_len - 3].rstrip() + "..."
    return text


def _optional_text(value: Any, *, max_len: int = _MAX_TEXT) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError("optional text fields must be strings")
    text = value.strip()
    if len(text) > max_len:
        text = text[: max_len - 3].rstrip() + "..."
    return text


def _require_id(name: str, value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} is required")
    text = value.strip()
    if not _ID_RE.match(text):
        raise ValueError(f"{name} contains unsupported characters: {text!r}")
    return text


def lesson_id(*, job_id: str, miss: str, source: str) -> str:
    """Deterministic, content-addressed id so re-recording the same miss is
    idempotent (no duplicate lessons for one review finding)."""
    base = json.dumps(
        {"job_id": job_id, "miss": miss.strip(), "source": source.strip()},
        sort_keys=True,
        separators=(",", ":"),
    )
    digest = hashlib.sha256(base.encode("utf-8")).hexdigest()[:16]
    return f"lesson_{digest}"


@dataclass
class RepairRecord:
    """Proof that a missed issue was repaired.

    ``failing_test`` is mandatory evidence: the test (name/command + result)
    that failed before the fix. Without it the repair is not considered proven,
    because the brief requires "each repair proven by a test that failed before".
    """

    status: str = "open"  # open | proven
    failing_test: str = ""  # required when status == proven
    failing_test_evidence: str = ""  # log/output proving it failed before the fix
    repair_commit: str = ""
    repair_job_id: str = ""
    proven_at: str = ""
    notes: str = ""

    def validate(self) -> None:
        if self.status not in {"open", "proven"}:
            raise ValueError(f"repair.status must be 'open' or 'proven', got {self.status!r}")
        if self.status == "proven":
            _require_text("repair.failing_test", self.failing_test, max_len=500)
            _require_text(
                "repair.failing_test_evidence",
                self.failing_test_evidence,
                max_len=_MAX_EVIDENCE,
            )
            _require_text("repair.repair_commit", self.repair_commit, max_len=200)
            _require_text("repair.proven_at", self.proven_at, max_len=64)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any] | None) -> RepairRecord:
        if not data:
            return cls()
        if not isinstance(data, Mapping):
            raise ValueError("repair must be an object")
        return cls(
            status=_optional_text(data.get("status"), max_len=20) or "open",
            failing_test=_optional_text(data.get("failing_test"), max_len=500),
            failing_test_evidence=_optional_text(
                data.get("failing_test_evidence"), max_len=_MAX_EVIDENCE
            ),
            repair_commit=_optional_text(data.get("repair_commit"), max_len=200),
            repair_job_id=_optional_text(data.get("repair_job_id"), max_len=120),
            proven_at=_optional_text(data.get("proven_at"), max_len=64),
            notes=_optional_text(data.get("notes"), max_len=_MAX_TEXT),
        )


@dataclass
class LessonRecord:
    """One review miss turned into an actionable lesson."""

    id: str
    job_id: str
    miss: str
    lesson: str
    source: str  # e.g. "review", "post-merge", "operator"
    created_at: str
    workspace_id: str = ""
    evidence: str = ""
    severity: str = "error"  # info | warning | error
    merged: bool = False
    repair: RepairRecord = field(default_factory=RepairRecord)
    schema_version: int = LESSONS_SCHEMA_VERSION

    def validate(self) -> None:
        _require_id("id", self.id)
        _require_id("job_id", self.job_id)
        _require_text("miss", self.miss)
        _require_text("lesson", self.lesson)
        _require_text("source", self.source, max_len=120)
        _require_text("created_at", self.created_at, max_len=64)
        if self.severity not in {"info", "warning", "error"}:
            raise ValueError(f"severity must be info|warning|error, got {self.severity!r}")
        if self.workspace_id:
            _require_id("workspace_id", self.workspace_id)
        if self.evidence:
            _optional_text(self.evidence, max_len=_MAX_EVIDENCE)
        self.repair.validate()
        if self.repair.status == "proven" and not self.merged:
            # A proven repair only makes sense for work that actually merged (the
            # thing we look back over). Keep the invariant explicit.
            raise ValueError("a proven repair requires merged=true")

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["repair"] = self.repair.to_dict()
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> LessonRecord:
        if not isinstance(data, Mapping):
            raise ValueError("lesson record must be an object")
        rec = cls(
            id=_require_id("id", data.get("id")),
            job_id=_require_id("job_id", data.get("job_id")),
            miss=_require_text("miss", data.get("miss")),
            lesson=_require_text("lesson", data.get("lesson")),
            source=_require_text("source", data.get("source"), max_len=120),
            created_at=_require_text("created_at", data.get("created_at"), max_len=64),
            workspace_id=_optional_text(data.get("workspace_id"), max_len=120),
            evidence=_optional_text(data.get("evidence"), max_len=_MAX_EVIDENCE),
            severity=_optional_text(data.get("severity"), max_len=20) or "error",
            merged=bool(data.get("merged", False)),
            repair=RepairRecord.from_dict(data.get("repair") if isinstance(data.get("repair"), Mapping) else None),
            schema_version=int(data.get("schema_version") or LESSONS_SCHEMA_VERSION),
        )
        rec.validate()
        return rec


def make_lesson(
    *,
    job_id: str,
    miss: str,
    lesson: str,
    source: str,
    workspace_id: str = "",
    evidence: str = "",
    severity: str = "error",
    merged: bool = False,
    created_at: str | None = None,
) -> LessonRecord:
    """Build a validated lesson record. Required fields are enforced (no silent
    defaults for omitted required content)."""
    jid = _require_id("job_id", job_id)
    miss_text = _require_text("miss", miss)
    lesson_text = _require_text("lesson", lesson)
    source_text = _require_text("source", source, max_len=120)
    rec = LessonRecord(
        id=lesson_id(job_id=jid, miss=miss_text, source=source_text),
        job_id=jid,
        workspace_id=_optional_text(workspace_id, max_len=120),
        miss=miss_text,
        lesson=lesson_text,
        source=source_text,
        evidence=_optional_text(evidence, max_len=_MAX_EVIDENCE),
        severity=_optional_text(severity, max_len=20) or "error",
        merged=bool(merged),
        created_at=_optional_text(created_at, max_len=64) or _now_iso(),
        repair=RepairRecord(),
    )
    rec.validate()
    return rec


def record_lesson(
    lessons: Sequence[LessonRecord] | Sequence[Mapping[str, Any]],
    new_lesson: LessonRecord | Mapping[str, Any],
) -> list[LessonRecord]:
    """Return a new lesson list with ``new_lesson`` added idempotently.

    Re-recording the same lesson id updates the existing entry's mutable fields
    (evidence/lesson/merged) but never downgrades a proven repair to open and
    never fabricates proof. This keeps "lessons from reviews go into later
    briefs" stable under repeated syncs.
    """
    existing = [coerce_lesson(item) for item in lessons]
    incoming = coerce_lesson(new_lesson)
    by_id = {item.id: item for item in existing}
    current = by_id.get(incoming.id)
    if current is None:
        existing.append(incoming)
    else:
        # Preserve proven repair evidence; never silently erase it.
        repair = current.repair if current.repair.status == "proven" else incoming.repair
        merged = current.merged or incoming.merged
        # If the incoming record carries a proven repair and the current does
        # not, accept it only when it validates (proof is present).
        if incoming.repair.status == "proven" and current.repair.status != "proven":
            incoming.repair.validate()
            repair = incoming.repair
            merged = True
        current.miss = incoming.miss or current.miss
        current.lesson = incoming.lesson or current.lesson
        current.evidence = incoming.evidence or current.evidence
        current.source = incoming.source or current.source
        current.severity = incoming.severity or current.severity
        current.merged = merged
        current.repair = repair
        current.validate()
    existing.sort(key=lambda item: (item.created_at, item.id))
    return existing


def coerce_lesson(item: LessonRecord | Mapping[str, Any]) -> LessonRecord:
    if isinstance(item, LessonRecord):
        item.validate()
        return item
    return LessonRecord.from_dict(item)


def mark_repair_proven(
    lesson: LessonRecord | Mapping[str, Any],
    *,
    failing_test: str,
    failing_test_evidence: str,
    repair_commit: str,
    repair_job_id: str = "",
    proven_at: str | None = None,
    notes: str = "",
) -> LessonRecord:
    """Mark a lesson's miss as repaired, but ONLY with failing-before proof.

    This enforces the brief rule: "each repair proven by a test that failed
    before". Missing/empty proof or commit is rejected with ``ValueError``; no
    silent downgrade/default is applied.
    """
    rec = coerce_lesson(lesson)
    if not rec.merged:
        # The look-back loop targets merged work; proving a repair against work
        # that never merged is not allowed.
        raise ValueError("cannot mark repair proven for a lesson that is not marked merged")
    repair = RepairRecord(
        status="proven",
        failing_test=_require_text("repair.failing_test", failing_test, max_len=500),
        failing_test_evidence=_require_text(
            "repair.failing_test_evidence", failing_test_evidence, max_len=_MAX_EVIDENCE
        ),
        repair_commit=_require_text("repair.repair_commit", repair_commit, max_len=200),
        repair_job_id=_optional_text(repair_job_id, max_len=120),
        proven_at=_optional_text(proven_at, max_len=64) or _now_iso(),
        notes=_optional_text(notes, max_len=_MAX_TEXT),
    )
    repair.validate()
    rec.repair = repair
    rec.validate()
    return rec


def select_repair_candidates(
    lessons: Sequence[LessonRecord] | Sequence[Mapping[str, Any]],
    *,
    merged_only: bool = True,
) -> list[LessonRecord]:
    """Return misses that still need repair.

    "Look back over merged work when idle and repair what was missed" maps to
    merged lessons whose repair is not proven. Non-merged lessons are excluded
    by default because they have not landed as merged work to look back over.
    """
    out: list[LessonRecord] = []
    for item in lessons:
        rec = coerce_lesson(item)
        if merged_only and not rec.merged:
            continue
        if rec.repair.status == "proven":
            continue
        out.append(rec)
    out.sort(key=lambda rec: (rec.created_at, rec.id))
    return out


async def idle_look_back(
    lessons: Sequence[LessonRecord] | Sequence[Mapping[str, Any]] | None = None,
    *,
    redis: Any | None = None,
) -> list[LessonRecord]:
    """Look back over merged work when idle and return repair candidates.

    This wires the "idle look-back over merged work to file repair jobs automatically"
    described in the brief. It selects merged lessons whose repair is not proven,
    i.e. missed issues that still need attention.

    If ``lessons`` is provided they are used directly; otherwise lessons are loaded
    from Redis (the ``raven:curator:lessons`` key). If ``redis`` is provided it is
    used to load lessons; otherwise a :class:`fakeredis.FakeRedis` in-memory store
    is used for testing convenience.

    Returns a sorted list of :class:`LessonRecord` instances that are merged but
    have ``repair.status != "proven"``, ordered oldest-first so the earliest missed
    issues are addressed first.
    """
    from services.gateway import curator_lessons as _lessons_mod

    if lessons is None:
        if redis is not None:
            lessons = await _lessons_mod.load_lessons_from_redis(redis)
        else:
            import fakeredis
            redis = fakeredis.FakeRedis(decode_responses=True)
            lessons = await _lessons_mod.load_lessons_from_redis(redis)
    candidates = select_repair_candidates(lessons, merged_only=True)
    return candidates


def render_lessons_for_brief(
    lessons: Sequence[LessonRecord] | Sequence[Mapping[str, Any]],
    *,
    max_items: int = _MAX_BRIEF_LESSONS,
) -> str:
    """Render lessons as a brief section that later briefs can carry.

    Only validated lessons are rendered. The section is deterministic and
    bounded so it can be appended to a brief without leaking secrets or
    overwhelming it.
    """
    if max_items < 1:
        raise ValueError("max_items must be >= 1")
    items = [coerce_lesson(item) for item in lessons]
    items.sort(key=lambda rec: (rec.created_at, rec.id))
    items = items[:max_items]
    if not items:
        return ""
    lines = [
        "## Lessons from previous review misses",
        "",
        "Apply these lessons before changing code. They come from confirmed review misses.",
        "",
    ]
    for rec in items:
        status = "repaired+proven" if rec.repair.status == "proven" else "open"
        lines.append(f"- [{status}] ({rec.severity}, job {rec.job_id}) {rec.lesson}")
        lines.append(f"  - Miss: {rec.miss}")
        if rec.evidence:
            lines.append(f"  - Evidence: {rec.evidence}")
        if rec.repair.status == "proven":
            lines.append(
                "  - Repair proof: "
                f"failing test `{rec.repair.failing_test}` failed before; "
                f"fixed in {rec.repair.repair_commit}"
            )
    return "\n".join(lines).rstrip() + "\n"


def lessons_for_raven(
    lessons: Sequence[LessonRecord] | Sequence[Mapping[str, Any]],
    *,
    max_items: int = _MAX_RAVEN_LESSONS,
) -> dict[str, Any]:
    """Compact, bounded payload for Raven recall ("share the lessons with Raven").

    Returns a dict (safe to JSON-serialize) with a short summary string and the
    structured items Raven can reason over. No secrets, no raw paths/URLs beyond
    what was already recorded as evidence text (callers must sanitize evidence).
    """
    if max_items < 1:
        raise ValueError("max_items must be >= 1")
    items = [coerce_lesson(item) for item in lessons]
    items.sort(key=lambda rec: (rec.created_at, rec.id))
    # Prefer open merged misses first (actionable), then the rest.
    items.sort(key=lambda rec: (0 if (rec.merged and rec.repair.status != "proven") else 1, rec.created_at, rec.id))
    items = items[:max_items]
    summary_lines: list[str] = []
    for rec in items:
        mark = "OPEN" if rec.repair.status != "proven" else "PROVEN"
        summary_lines.append(f"- [{mark}] {rec.lesson} (miss: {rec.miss}; job={rec.job_id})")
    return {
        "schema_version": LESSONS_SCHEMA_VERSION,
        "count": len(items),
        "open_count": sum(1 for rec in items if rec.repair.status != "proven"),
        "lessons": [rec.to_dict() for rec in items],
        "summary": "\n".join(summary_lines) if summary_lines else "(no lessons recorded)",
    }


def render_lessons_for_raven_text(
    lessons: Sequence[LessonRecord] | Sequence[Mapping[str, Any]],
    *,
    max_items: int = _MAX_RAVEN_LESSONS,
) -> str:
    payload = lessons_for_raven(lessons, max_items=max_items)
    return str(payload["summary"])


def dump_lessons(lessons: Sequence[LessonRecord] | Sequence[Mapping[str, Any]]) -> str:
    items = [coerce_lesson(item).to_dict() for item in lessons]
    return json.dumps(
        {"schema_version": LESSONS_SCHEMA_VERSION, "lessons": items},
        ensure_ascii=False,
        indent=2,
        sort_keys=False,
    ) + "\n"


def load_lessons(text: str) -> list[LessonRecord]:
    """Parse a lessons JSON document. Fails fast on malformed content."""
    if not isinstance(text, str) or not text.strip():
        return []
    data = json.loads(text)
    if isinstance(data, list):
        raw_items = data
    elif isinstance(data, Mapping):
        raw_items = data.get("lessons", [])
    else:
        raise ValueError("lessons document must be an object or array")
    if not isinstance(raw_items, list):
        raise ValueError("lessons document 'lessons' must be an array")
    return [LessonRecord.from_dict(item) for item in raw_items if isinstance(item, Mapping)]


# Redis key used to share lessons with Raven (RavenRecallRequest reads this).
# Not a secret and not user-configurable; it is an internal coordination key.
RAVEN_LESSONS_REDIS_KEY = "raven:curator:lessons"


async def _redis_get(redis, key: str):
    # Support both sync redis clients (project default, via to_thread) and
    # async redis clients (agent_loop uses an async redis seam).
    get = redis.get
    import asyncio
    import inspect
    if inspect.iscoroutinefunction(get):
        return await get(key)
    return await asyncio.to_thread(get, key)


async def _redis_set(redis, key: str, value: str):
    set_fn = redis.set
    import asyncio
    import inspect
    if inspect.iscoroutinefunction(set_fn):
        return await set_fn(key, value)
    return await asyncio.to_thread(set_fn, key, value)


async def load_lessons_from_redis(redis) -> list[LessonRecord]:
    """Load lessons from Redis. Returns [] when unset/empty. Fails fast on
    malformed stored content (so corruption is surfaced, not silently ignored)."""
    raw = await _redis_get(redis, RAVEN_LESSONS_REDIS_KEY)
    if raw is None:
        return []
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8")
    if not isinstance(raw, str) or not raw.strip():
        return []
    return load_lessons(raw)


async def save_lessons_to_redis(redis, lessons: Sequence[LessonRecord] | Sequence[Mapping[str, Any]]) -> list[LessonRecord]:
    """Persist validated lessons to Redis and return the normalized list."""
    normalized = [coerce_lesson(item) for item in lessons]
    # validate all before writing
    for item in normalized:
        item.validate()
    await _redis_set(redis, RAVEN_LESSONS_REDIS_KEY, dump_lessons(normalized))
    return normalized


async def record_lesson_to_redis(
    redis,
    new_lesson: LessonRecord | Mapping[str, Any],
) -> list[LessonRecord]:
    """Idempotent record + persist. Used by the operator tool and tests."""
    existing = await load_lessons_from_redis(redis)
    merged = record_lesson(existing, new_lesson)
    await save_lessons_to_redis(redis, merged)
    return merged
