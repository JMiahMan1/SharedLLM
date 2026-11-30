# services/rag/lesson_kinds.py
"""What may be stored in ``system_learnings``.

``system_learnings`` is the household's lesson store, not a general-purpose
scratch collection. Every writer in the codebase stamps ``metadata["type"]``
with one of the values below; anything else (Redis chat transcripts, job
payloads, log dumps, ...) must be rejected at the ingest boundary instead of
being silently filed among the lessons.

The names in this set are the real metadata values the code produces, not the
conceptual labels used in docs:

* ``learning``             — execution learning handler and seeded protocol lessons
* ``benchmark_curriculum`` — benchmark category lessons
* ``benchmark_result``     — benchmark score update written onto those lessons
* ``improvement_proposal`` — accepted trainer proposals
* ``worked_example``       — teacher trace lessons
* ``avoid``                — Raven failure lessons
"""

from typing import Any

LESSON_TYPES: frozenset[str] = frozenset({
    "learning",
    "benchmark_curriculum",
    "benchmark_result",
    "improvement_proposal",
    "worked_example",
    "avoid",
})


def lesson_type(metadata: Any) -> str:
    """The normalised ``type`` of a candidate lesson (empty when absent)."""
    if not isinstance(metadata, dict):
        return ""
    return str(metadata.get("type") or "").strip().lower()


def is_lesson(metadata: Any) -> bool:
    """Whether these metadata describe a lesson allowed into ``system_learnings``."""
    return lesson_type(metadata) in LESSON_TYPES
