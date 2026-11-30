#!/usr/bin/env python3
"""List rows in ``system_learnings`` that are not lessons (dry run).

The lesson collection has held Redis chat transcripts, job payloads and log
dumps. This script reports their ids, metadata types and counts so a person can
decide what to do. It never reads or prints lesson content and never writes to
the database.

Usage::

    python scripts/lessons_find_non_lessons.py [--db /data/rag.db]

``--db`` defaults to ``$RAG_DB_PATH`` (itself defaulting to ``/data/rag.db``).
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from services.rag.lesson_kinds import LESSON_TYPES, lesson_type

COLLECTION = "system_learnings"


def find_non_lessons(db_path: str) -> dict:
    if not os.path.exists(db_path):
        raise FileNotFoundError(db_path)
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            "SELECT id, metadata FROM rag_items WHERE collection_name = ? ORDER BY id",
            [COLLECTION],
        ).fetchall()
    finally:
        conn.close()

    by_type: Counter[str] = Counter()
    non_lessons: list[dict[str, str]] = []
    for row in rows:
        try:
            metadata = json.loads(row["metadata"] or "{}")
        except (TypeError, ValueError):
            metadata = {}
        kind = lesson_type(metadata) or "(missing)"
        by_type[kind] += 1
        if kind not in LESSON_TYPES:
            non_lessons.append({"id": row["id"], "type": kind})

    return {
        "db": db_path,
        "collection": COLLECTION,
        "lesson_types": sorted(LESSON_TYPES),
        "total_rows": len(rows),
        "counts_by_type": dict(sorted(by_type.items())),
        "non_lesson_count": len(non_lessons),
        "non_lessons": non_lessons,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--db",
        default=os.getenv("RAG_DB_PATH", "/data/rag.db"),
        help="Path to the RAG SQLite database (read-only)",
    )
    args = parser.parse_args(argv)

    try:
        report = find_non_lessons(args.db)
    except FileNotFoundError:
        print(f"error: no RAG database at {args.db}", file=sys.stderr)
        return 2
    except sqlite3.Error as exc:
        print(f"error: could not read {args.db}: {exc}", file=sys.stderr)
        return 2

    print(json.dumps(report, indent=2, sort_keys=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
