"""``system_learnings`` accepts lessons only.

Redis chat transcripts, job payloads and log dumps were ingested into the
lesson collection with their own metadata types. These tests pin the
allow-list at every write boundary.
"""

import pytest
from fastapi import HTTPException

from services.rag import db
from services.rag import main as rag_main
from services.rag.lesson_kinds import LESSON_TYPES
from services.rag.schemas import IngestRequest
from services.rag.store import NumpyVecAdapter

DIM = 8


def _install_fakes(tmp_path):
    conn = db.get_db_connection(str(tmp_path / "rag.db"))
    db.init_schema(conn, DIM)
    rag_main.conn = conn
    rag_main.adapter = NumpyVecAdapter(conn)
    rag_main.embedder = object()
    rag_main.embed = lambda texts: [[0.0] * DIM for _ in texts]
    rag_main.EMBEDDING_DIM = DIM
    return conn


def _rows(conn):
    return conn.execute(
        "SELECT id, metadata FROM rag_items WHERE collection_name = 'system_learnings'"
    ).fetchall()


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["redis_chat_history", "redis_logs", "redis_jobs"])
async def test_chat_job_and_log_rows_are_refused(tmp_path, kind):
    conn = _install_fakes(tmp_path)

    with pytest.raises(HTTPException) as exc:
        await rag_main.ingest(
            IngestRequest(
                user_id="default",
                content="household chat text that must never become a lesson",
                collection_name="system_learnings",
                metadata={"id": f"redis-{kind}", "type": kind},
            )
        )

    assert exc.value.status_code == 422
    assert _rows(conn) == []


@pytest.mark.asyncio
async def test_a_missing_type_is_refused(tmp_path):
    conn = _install_fakes(tmp_path)

    with pytest.raises(HTTPException) as exc:
        await rag_main.ingest(
            IngestRequest(
                user_id="default",
                content="unlabelled text",
                collection_name="system_learnings",
                metadata={"id": "unlabelled"},
            )
        )

    assert exc.value.status_code == 422
    assert _rows(conn) == []


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", sorted(LESSON_TYPES))
async def test_every_lesson_kind_the_code_produces_is_accepted(tmp_path, kind):
    conn = _install_fakes(tmp_path)

    resp = await rag_main.ingest(
        IngestRequest(
            user_id="default",
            content="a real lesson",
            collection_name="system_learnings",
            metadata={"id": f"lesson-{kind}", "type": kind},
        )
    )

    assert resp["status"] == "SUCCESS"
    assert len(_rows(conn)) == 1


@pytest.mark.asyncio
async def test_other_collections_are_not_restricted(tmp_path):
    conn = _install_fakes(tmp_path)

    resp = await rag_main.ingest(
        IngestRequest(
            user_id="default",
            content="a nextcloud note",
            collection_name="nextcloud_files",
            metadata={"path": "/note.md"},
        )
    )

    assert resp["status"] == "SUCCESS"
    assert len(_rows(conn)) == 0


@pytest.mark.asyncio
async def test_the_redis_ingest_endpoint_refuses_everything():
    with pytest.raises(HTTPException) as exc:
        await rag_main.ingest_redis({"user_id": "default"})

    assert exc.value.status_code == 422


@pytest.mark.asyncio
async def test_sync_files_refuses_non_lessons_for_the_lesson_collection(tmp_path):
    conn = _install_fakes(tmp_path)

    with pytest.raises(HTTPException) as exc:
        await rag_main.sync_files(
            {
                "user_id": "default",
                "collection_name": "system_learnings",
                "chunks": [
                    {
                        "content": "log line that is not a lesson",
                        "metadata": {"path": "logs", "type": "redis_logs"},
                    }
                ],
            }
        )

    assert exc.value.status_code == 422
    assert _rows(conn) == []
