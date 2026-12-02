# services/rag/db.py
"""SQLite connection management and schema initialization for the RAG service.

Replaces ChromaDB with a native SQLite database backed by the ``sqlite-vec``
extension (with a pure-Python/numpy fallback handled in ``store.py``).

The embedding dimension is detected dynamically at startup from the active
``EMBEDDING_MODEL``. The migration blueprint hardcodes ``float[384]``, but the
deployed model (``nomic-ai/nomic-embed-text-v1.5``) produces **768-dimensional**
vectors. Declaring the ``vec0`` virtual table with the wrong dimension would
corrupt every insert, so we never trust a hardcoded value; we probe the model.
"""
import logging
import os
import sqlite3

# Where the RAG database lives. ChromaDB used CHROMA_PERSIST_DIR=/data/chroma_db;
# the new sqlite database lives alongside it at /data/rag.db.
RAG_DB_PATH = os.getenv("RAG_DB_PATH", "/data/rag.db").strip() or "/data/rag.db"

# The relational collections are stored in the generic `rag_items` table.
GENERIC_COLLECTIONS = {
    "nextcloud_files",
    "home_devices",
    "system_capabilities",
    "system_learnings",
    "user_facts",
    "intercom_facts",
    "telemetry_alerts",
}

# Collections that also have a dedicated relational table (Section 6 of the
# migration blueprint). These are mirrored into `rag_items` for unified vector
# search while keeping structured columns available for relational queries.
STRUCTURED_COLLECTIONS = {
    "mission_history",
    "conversation_memory",
    "network_topology",
}


def get_db_connection(
    db_path: str = RAG_DB_PATH, *, check_same_thread: bool = True
) -> sqlite3.Connection:
    """Open a SQLite connection with WAL mode and the sqlite-vec extension.

    If the ``sqlite_vec`` extension cannot be loaded (e.g. Python's ``sqlite3``
    was built without extension support), the connection is still returned; the
    store layer will fall back to the numpy adapter which does not need it.
    """
    conn = sqlite3.connect(db_path, check_same_thread=check_same_thread)
    conn.row_factory = sqlite3.Row

    # 1. WAL mode: allow concurrent reads while writing.
    conn.execute("PRAGMA journal_mode=WAL;")
    # 2. Wait up to 10s instead of raising "database is locked".
    conn.execute("PRAGMA busy_timeout=10000;")
    conn.execute("PRAGMA foreign_keys=ON;")

    # 3. Load sqlite-vec extension (best effort).
    try:
        conn.enable_load_extension(True)
        import sqlite_vec  # pyright: ignore[reportMissingImports]

        sqlite_vec.load(conn)
        conn.enable_load_extension(False)
    except Exception as e:  # pragma: no cover - environment dependent
        conn.enable_load_extension(False)
        # The store layer decides whether to fall back to numpy.
        import logging

        logging.getLogger("rag").warning(f"sqlite-vec extension unavailable: {e}")

    return conn


def detect_dimension(embed_fn, fallback: int = 768) -> int:
    """Detect the embedding dimension by probing the active model.

    Never trusts a hardcoded value. Falls back to ``fallback`` (the known
    dimension for the deployed nomic model) only if probing fails.
    """
    try:
        probe = list(embed_fn(["__dimension_probe__"]))
        if probe and len(probe[0]) > 0:
            return len(probe[0])
    except Exception as e:  # pragma: no cover - environment dependent
        import logging

        logging.getLogger("rag").warning(f"Embedding dimension probe failed: {e}")
    return fallback


def _migrate_sim_problems_columns(cur: sqlite3.Connection | sqlite3.Cursor) -> None:
    """Add the SIM columns introduced after the first ledger ship.

    ``ALTER TABLE ... ADD COLUMN`` is the only safe in-place migration SQLite
    offers, so each addition is guarded by ``PRAGMA table_info``. Existing rows
    keep their data; ``family_stats`` defaults to an empty object and
    ``embedding`` stays ``NULL`` until the row is next recorded or queried.
    """
    columns = {str(row[1]) for row in cur.execute("PRAGMA table_info(sim_problems)").fetchall()}
    additions = (
        ("embedding", "TEXT"),
        ("family_stats", "TEXT NOT NULL DEFAULT '{}'"),
    )
    for name, ddl in additions:
        if name not in columns:
            cur.execute(f"ALTER TABLE sim_problems ADD COLUMN {name} {ddl}")


def create_sim_tables(cur: sqlite3.Connection | sqlite3.Cursor) -> None:
    """Create the Self-Improvement Memory ledger (idempotent).

    ``sim_problems`` is the current, problem-grouped view (one row per stable
    scope/user/harness/category/signature). ``sim_attempts`` is the append-only
    history, including the attempts that regressed and retired a rule; proposer
    agents read it so they never re-try a failed fix.
    """
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS sim_problems (
            problem_id TEXT PRIMARY KEY,
            scope TEXT NOT NULL,
            user_id TEXT NOT NULL,
            harness TEXT NOT NULL,
            category TEXT NOT NULL,
            signature TEXT NOT NULL,
            rationale TEXT NOT NULL,
            edit_or_rule TEXT NOT NULL,
            predicted_outcome TEXT NOT NULL DEFAULT '',
            observed_outcome TEXT NOT NULL DEFAULT '',
            outcome_status TEXT NOT NULL DEFAULT 'pending',
            status TEXT NOT NULL DEFAULT 'candidate',
            requires_admin INTEGER NOT NULL DEFAULT 0,
            tags TEXT NOT NULL DEFAULT '[]',
            verified_models TEXT NOT NULL DEFAULT '[]',
            regressed_models TEXT NOT NULL DEFAULT '[]',
            model TEXT NOT NULL DEFAULT '',
            model_family TEXT NOT NULL DEFAULT '',
            domain TEXT NOT NULL DEFAULT '',
            round INTEGER NOT NULL DEFAULT 0,
            retrieval_count INTEGER NOT NULL DEFAULT 0,
            created_at INTEGER NOT NULL,
            updated_at INTEGER NOT NULL,
            last_used_at INTEGER
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS sim_attempts (
            attempt_id TEXT PRIMARY KEY,
            problem_id TEXT NOT NULL,
            harness TEXT NOT NULL,
            model TEXT NOT NULL DEFAULT '',
            model_family TEXT NOT NULL DEFAULT '',
            domain TEXT NOT NULL DEFAULT '',
            round INTEGER NOT NULL DEFAULT 0,
            rationale TEXT NOT NULL DEFAULT '',
            edit_or_rule TEXT NOT NULL DEFAULT '',
            predicted_outcome TEXT NOT NULL DEFAULT '',
            observed_outcome TEXT NOT NULL DEFAULT '',
            outcome_status TEXT NOT NULL DEFAULT 'pending',
            created_at INTEGER NOT NULL,
            updated_at INTEGER NOT NULL,
            FOREIGN KEY(problem_id) REFERENCES sim_problems(problem_id) ON DELETE CASCADE
        )
        """
    )
    _migrate_sim_problems_columns(cur)
    for index, table, columns in (
        ("idx_sim_problems_scope_user", "sim_problems", "scope, user_id"),
        ("idx_sim_problems_harness", "sim_problems", "harness"),
        ("idx_sim_problems_status", "sim_problems", "status"),
        ("idx_sim_problems_problem", "sim_problems", "problem_id"),
        ("idx_sim_attempts_problem", "sim_attempts", "problem_id"),
        ("idx_sim_attempts_family", "sim_attempts", "model_family"),
    ):
        cur.execute(f"CREATE INDEX IF NOT EXISTS {index} ON {table}({columns})")


def init_schema(conn: sqlite3.Connection, dim: int) -> None:
    """Create all tables. ``dim`` is the (dynamically detected) embedding size."""
    cur = conn.cursor()

    # Generic metadata table: holds every collection's items.
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS rag_items (
            id TEXT PRIMARY KEY,
            collection_name TEXT NOT NULL,
            user_id TEXT NOT NULL,
            content TEXT NOT NULL,
            metadata TEXT NOT NULL,
            created_at INTEGER NOT NULL,
            indexed_at TEXT NOT NULL,
            usage_count INTEGER NOT NULL DEFAULT 0,
            last_used_at TEXT
        )
        """
    )
    cur.execute(
        "CREATE INDEX IF NOT EXISTS idx_rag_items_lookup "
        "ON rag_items(collection_name, user_id)"
    )

    # Incremental migration: older DBs lack the usage-tracking columns.
    # Must run BEFORE any index referencing those columns is created.
    _migrate_rag_items_usage_columns(cur)

    cur.execute(
        "CREATE INDEX IF NOT EXISTS idx_rag_items_usage "
        "ON rag_items(collection_name, usage_count DESC)"
    )

    # Vector table. Dimension is dynamic, never hardcoded. Created only when the
    # sqlite-vec extension is available; otherwise the numpy fallback adapter
    # (which uses the regular `vec_store` table) is used and this is skipped.
    #
    # The vec0 table carries the collection/user as metadata columns so the KNN
    # can be filtered per-collection directly in the WHERE clause (the documented
    # sqlite-vec pattern). Older databases created the table as
    # ``vec0(id, embedding)`` with NO metadata columns; a global KNN there had to
    # be JOIN-filtered afterwards, which dropped in-collection hits once other
    # collections crowded the top-k (semantic lesson search returned 0). Migrate
    # such tables by dropping and recreating with the metadata columns; the
    # startup reindex repopulates every vector from ``rag_items`` (source of
    # truth), so no data is lost.
    try:
        _migrate_vec_rag_items_schema(cur, dim)
        create_vec_table(cur, dim)
    except Exception as e:  # pragma: no cover - environment dependent
        logging.getLogger("rag").warning(
            f"vec0 extension unavailable; skipping vec_rag_items (using numpy fallback): {e}"
        )

    # BM25 keyword search via FTS5 (best effort; skipped if unavailable).
    try:
        cur.execute(
            """
            CREATE VIRTUAL TABLE IF NOT EXISTS rag_fts USING fts5(
                id UNINDEXED,
                content,
                collection_name UNINDEXED,
                user_id UNINDEXED
            )
            """
        )
    except Exception as e:  # pragma: no cover - environment dependent
        logging.getLogger("rag").warning(f"FTS5 unavailable, BM25 disabled: {e}")

    # numpy fallback vector store (used when sqlite-vec is missing).
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS vec_store (
            id TEXT PRIMARY KEY,
            collection_name TEXT NOT NULL,
            user_id TEXT NOT NULL,
            embedding BLOB NOT NULL
        )
        """
    )
    cur.execute(
        "CREATE INDEX IF NOT EXISTS idx_vec_store_lookup "
        "ON vec_store(collection_name, user_id)"
    )

    # Active lesson IDs injected into each mission. Outcomes are scored once,
    # after the worker knows the mission's authoritative final status.
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS lesson_mission_injections (
            mission_id TEXT NOT NULL,
            lesson_id TEXT NOT NULL,
            user_id TEXT NOT NULL,
            final_status TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            finalized_at TEXT,
            PRIMARY KEY (mission_id, lesson_id)
        )
        """
    )
    cur.execute(
        "CREATE INDEX IF NOT EXISTS idx_lesson_mission_outcome "
        "ON lesson_mission_injections(mission_id, user_id, final_status)"
    )

    # Section 6: dedicated relational tables
    # NOTE: Vectors for *all* collections (including the structured ones below)
    # live in the unified `vec_rag_items` table keyed by the same id. We do not
    # create per-collection vec0 tables; that would duplicate the embedding
    # dimension config and risk mismatch. The dedicated tables below hold the
    # structured relational columns; similarity search always goes through
    # `rag_items` + `vec_rag_items` filtered by `collection_name`.

    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS mission_history (
            mission_id TEXT PRIMARY KEY,
            task_description TEXT NOT NULL,
            final_status TEXT NOT NULL,
            error_summary TEXT,
            steps_json TEXT NOT NULL,
            content TEXT NOT NULL,
            user_id TEXT NOT NULL DEFAULT 'default',
            created_at INTEGER NOT NULL
        )
        """
    )

    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS conversation_memory (
            utterance_id TEXT PRIMARY KEY,
            speaker TEXT NOT NULL,
            text_content TEXT NOT NULL,
            room_id TEXT NOT NULL,
            content TEXT NOT NULL,
            user_id TEXT NOT NULL DEFAULT 'default',
            timestamp INTEGER NOT NULL
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS network_topology (
            container_name TEXT PRIMARY KEY,
            ip_address TEXT NOT NULL,
            exposed_ports TEXT NOT NULL,
            discovered_services TEXT NOT NULL,
            network_name TEXT NOT NULL,
            content TEXT NOT NULL,
            user_id TEXT NOT NULL DEFAULT 'default'
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS telemetry_alerts (
            alert_id TEXT PRIMARY KEY,
            entity_id TEXT NOT NULL,
            alert_type TEXT NOT NULL,
            severity TEXT NOT NULL,
            content TEXT NOT NULL,
            user_id TEXT NOT NULL DEFAULT 'default',
            created_at INTEGER NOT NULL
        )
        """
    )

    # Two-tier Self-Improvement Memory: a problem-grouped ledger with an
    # append-only attempt history. System rows are shared (user_id='default');
    # user rows are isolated by user_id. Both live here rather than in rag_items
    # because their lifecycle is relational, not semantic.
    create_sim_tables(cur)

    # Persist the detected dimension so restarts stay consistent.
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS rag_meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        )
        """
    )
    cur.execute(
        "INSERT OR REPLACE INTO rag_meta(key, value) VALUES('embedding_dim', ?)",
        [str(dim)],
    )

    conn.commit()


def get_stored_dimension(conn: sqlite3.Connection) -> int | None:
    try:
        row = conn.execute(
            "SELECT value FROM rag_meta WHERE key='embedding_dim'"
        ).fetchone()
        return int(row["value"]) if row else None
    except Exception:
        return None


def create_vec_table(cur: sqlite3.Connection | sqlite3.Cursor, dim: int) -> None:
    """Create the ``vec_rag_items`` vec0 table with metadata columns.

    Single source of truth for the vector table DDL so every call site (schema
    init and dimension-mismatch rebuild) uses the same metadata-column shape.

    ``id`` is the vec0 primary key. As a plain metadata column, the
    ``DELETE ... WHERE id = ?`` in every upsert scanned all vectors (~50 ms at
    4k rows), so a 700-entity HA sync held the event loop for over a minute
    and the services probing ``/health`` meanwhile logged RAG as down.
    """
    cur.execute(
        f"""
        CREATE VIRTUAL TABLE IF NOT EXISTS vec_rag_items USING vec0(
            id text primary key,
            embedding float[{dim}],
            collection_name text,
            user_id text
        )
        """
    )


def _migrate_vec_rag_items_schema(cur: sqlite3.Cursor, dim: int) -> bool:
    """Rebuild an older ``vec_rag_items`` table in the current shape,
    PRESERVING the existing vectors (no re-embedding).

    Two older shapes exist: ``vec0(id, embedding)`` with no metadata columns
    (the KNN could not be scoped per collection), and the metadata-column
    table whose ``id`` was not the primary key (every upsert scanned the whole
    table). The vectors in both are the same model/dimension, so they are
    copied into the new table with collection/user taken from ``rag_items``
    (the source of truth). This is a blob copy, no model inference.

    Returns True if a migration was performed.
    """
    log = logging.getLogger("rag")
    row = cur.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='vec_rag_items'"
    ).fetchone()
    if not row:
        return False
    sql = (row[0] or "").lower()
    if "collection_name" in sql and "id text primary key" in sql:
        return False  # already current

    log.info("Rebuilding vec_rag_items with id as its primary key (preserving vectors)...")
    legacy = list(cur.execute("SELECT id, embedding FROM vec_rag_items"))
    meta = {
        r["id"]: (r["collection_name"], r["user_id"])
        for r in cur.execute("SELECT id, collection_name, user_id FROM rag_items")
    }
    cur.execute("DROP TABLE vec_rag_items")
    create_vec_table(cur, dim)
    preserved: set[str] = set()
    for r in legacy:
        m = meta.get(r["id"])
        if m is None or r["id"] in preserved:
            continue  # orphan vector, or a duplicate the old table allowed
        cur.execute(
            "INSERT INTO vec_rag_items(id, embedding, collection_name, user_id) "
            "VALUES(?, ?, ?, ?)",
            [r["id"], r["embedding"], m[0], m[1]],
        )
        preserved.add(r["id"])
    log.info(f"Rebuilt vec_rag_items: preserved {len(preserved)}/{len(legacy)} vectors")
    return True


def get_stored_model(conn: sqlite3.Connection) -> str | None:
    """Return the embedding model name last used to build the vector index.

    Used to detect when the active model changed so the index can be rebuilt
    (stale vectors from a previous model silently break semantic search).
    """
    try:
        row = conn.execute(
            "SELECT value FROM rag_meta WHERE key='embedding_model'"
        ).fetchone()
        return row["value"] if row else None
    except Exception:
        return None


def set_stored_model(conn: sqlite3.Connection, model: str) -> None:
    conn.execute(
        "INSERT INTO rag_meta(key, value) VALUES('embedding_model', ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        [model],
    )
    conn.commit()


def _migrate_rag_items_usage_columns(cur: sqlite3.Cursor) -> None:
    """Add usage-tracking columns to ``rag_items`` without recreating the table.

    Older databases were created before reuse tracking existed. ``CREATE TABLE``
    only runs on first creation, so we must add the columns explicitly here.
    """
    existing = {row[1] for row in cur.execute("PRAGMA table_info(rag_items)").fetchall()}
    if "usage_count" not in existing:
        cur.execute(
            "ALTER TABLE rag_items ADD COLUMN usage_count INTEGER NOT NULL DEFAULT 0"
        )
    if "last_used_at" not in existing:
        cur.execute("ALTER TABLE rag_items ADD COLUMN last_used_at TEXT")
    # Structured-lesson columns: a true source of truth, not a prose journal.
    # `rule`/`root_cause`/`outcome`/`confidence` are the reusable, honest
    # fields; `applied_count` is bumped ONLY when a lesson is actually
    # applied (vs `usage_count`, which counts mere retrievals).
    for col, ddl in (
        ("rule", "TEXT"),
        ("root_cause", "TEXT"),
        ("outcome", "TEXT DEFAULT 'success'"),
        ("confidence", "REAL DEFAULT 0.5"),
        ("applied_count", "INTEGER NOT NULL DEFAULT 0"),
        ("supersedes", "TEXT"),
    ):
        if col not in existing:
            cur.execute(f"ALTER TABLE rag_items ADD COLUMN {col} {ddl}")
