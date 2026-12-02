#!/usr/bin/env python3
"""Migrate Raven lessons to the evidence gate. Dry-run prints counts only."""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import sqlite3
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from services.rag.lesson_evidence import (
    LESSON_ACTIVE,
    LESSON_CANDIDATE,
    LESSON_REJECTED,
    LESSON_REVIEW,
    clean_evidence,
    evidence_confidence,
    evidence_mission_count,
    exact_duplicate_key,
    is_reflection_lesson,
    normalized_gap_key,
    sync_compact_content,
)


def _metadata(row: sqlite3.Row) -> dict:
    try:
        value = json.loads(row["metadata"] or "{}")
        return value if isinstance(value, dict) else {}
    except (TypeError, ValueError):
        return {}


def _merged_metadata(group: list[dict]) -> tuple[dict, str]:
    keeper = group[0]
    metadata = dict(keeper["metadata"])
    metadata["id"] = keeper["id"]
    # Legacy rows may carry either the scrubbed ``evidence`` list or the raw
    # per-mission ``mission_evidence`` the gateway sends.
    metadata["evidence"] = clean_evidence([
        entry
        for row in group
        for field in ("evidence", "mission_evidence")
        for entry in (row["metadata"].get(field) or [])
    ])
    metadata.pop("mission_evidence", None)
    metadata["gap_key"] = normalized_gap_key(metadata)
    for counter in ("injected_count", "injected_in_failed", "injected_in_completed"):
        metadata[counter] = sum(int(row["metadata"].get(counter) or 0) for row in group)
    metadata["confidence"] = evidence_confidence(metadata)
    metadata["evidence_mission_count"] = evidence_mission_count(metadata)
    previous = str(metadata.get("status") or "").lower()
    if previous not in {LESSON_ACTIVE, LESSON_REJECTED, LESSON_REVIEW}:
        # Legacy reflections carry no status and were all live. This is the
        # controlled place they flip: one mission's evidence stays a candidate;
        # two or more distinct missions (after duplicate collapse) are live.
        metadata["status"] = (
            LESSON_ACTIVE if evidence_mission_count(metadata) >= 2 else LESSON_CANDIDATE
        )
    metadata["tags"] = list(dict.fromkeys(
        tag for row in group for tag in (row["metadata"].get("tags") or [])
    ))
    content = sync_compact_content(keeper["content"], metadata)
    return metadata, content


def migrate(conn: sqlite3.Connection, *, apply: bool = False) -> dict[str, int]:
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        "SELECT id, user_id, content, metadata, created_at, usage_count, applied_count "
        "FROM rag_items WHERE collection_name = 'system_learnings' "
        "ORDER BY created_at, id"
    ).fetchall()
    groups: dict[tuple[str, str], list[dict]] = {}
    singles: list[dict] = []
    for row in rows:
        metadata = _metadata(row)
        item = {
            "id": row["id"], "user_id": row["user_id"], "content": row["content"],
            "metadata": metadata, "created_at": row["created_at"],
            "usage_count": int(row["usage_count"] or 0),
            "applied_count": int(row["applied_count"] or 0),
        }
        if is_reflection_lesson(metadata):
            key = (row["user_id"], exact_duplicate_key(row["content"], metadata))
            groups.setdefault(key, []).append(item)
        else:
            singles.append(item)

    counts = {
        "examined": len(rows), "candidates": 0, "active": 0,
        "duplicates": sum(len(group) - 1 for group in groups.values()), "changed": 0,
        "backup_created": 0,
    }
    operations: list[tuple[list[dict], dict, str]] = []
    for group in groups.values():
        metadata, content = _merged_metadata(group)
        operations.append((group, metadata, content))
        counts["candidates" if metadata["status"] == LESSON_CANDIDATE else "active"] += 1
    for item in singles:
        # Protocol, teacher, failure and curriculum lessons are outside the
        # reflection gate: they read as active and are left untouched.
        metadata = dict(item["metadata"])
        operations.append(([item], metadata, item["content"]))
        counts["active"] += 1

    for group, metadata, content in operations:
        keeper = group[0]
        usage = sum(row["usage_count"] for row in group)
        applied = sum(row["applied_count"] for row in group)
        changed = (
            content != keeper["content"] or metadata != keeper["metadata"]
            or usage != keeper["usage_count"] or applied != keeper["applied_count"]
            or len(group) > 1
        )
        if not changed:
            continue
        counts["changed"] += 1
        if not apply:
            continue
        conn.execute(
            "UPDATE rag_items SET content = ?, metadata = ?, confidence = ?, "
            "usage_count = ?, applied_count = ? WHERE id = ?",
            [content, json.dumps(metadata), float(metadata.get("confidence", 0.5)), usage, applied, keeper["id"]],
        )
        for duplicate in group[1:]:
            doc_id = duplicate["id"]
            tables = conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'lesson_mission_injections'"
            ).fetchone()
            if tables:
                conn.execute(
                    "UPDATE OR IGNORE lesson_mission_injections SET lesson_id = ? WHERE lesson_id = ?",
                    [keeper["id"], doc_id],
                )
                conn.execute("DELETE FROM lesson_mission_injections WHERE lesson_id = ?", [doc_id])
            conn.execute("DELETE FROM rag_items WHERE id = ?", [doc_id])
            for table in ("vec_store", "rag_fts", "vec_rag_items"):
                with contextlib.suppress(sqlite3.Error):
                    conn.execute(f"DELETE FROM {table} WHERE id = ?", [doc_id])
    if apply and counts["changed"]:
        conn.commit()
    elif apply:
        conn.rollback()
    return counts


def _backup(conn: sqlite3.Connection, db_path: Path) -> None:
    suffix = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    backup_path = db_path.with_name(f"{db_path.name}.pre-lessons-evidence-{suffix}.bak")
    target = sqlite3.connect(backup_path)
    try:
        conn.backup(target)
    finally:
        target.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="Back up rag.db, then apply changes")
    parser.add_argument("--db", default=os.getenv("RAG_DB_PATH", "/data/rag.db"))
    args = parser.parse_args()
    db_path = Path(args.db)
    conn = sqlite3.connect(db_path)
    try:
        if args.apply:
            _backup(conn, db_path)
        counts = migrate(conn, apply=args.apply)
        if args.apply:
            counts["backup_created"] = 1
        for key in ("examined", "candidates", "active", "duplicates", "changed", "backup_created"):
            print(f"{key}={counts[key]}")
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
