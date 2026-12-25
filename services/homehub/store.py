"""Persistence: one SQLite file holding the registry, the credentials and history.

Config entry ``data`` holds device credentials (ESPHome keys, HomeKit pairing
keys, TV tokens, cloud passwords), so it is Fernet-encrypted at rest with the
stack's ``FERNET_KEY``. Without a key the hub refuses to store credentials
rather than writing them in the clear.
"""
from __future__ import annotations

import contextlib
import fnmatch
import hashlib
import json
import os
import sqlite3
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import asdict, fields
from datetime import UTC, datetime, timedelta
from typing import Any

from services.homehub.core import Area, ConfigEntry, DeviceEntry, EntityEntry, State

SCHEMA = """
CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS config_entries (entry_id TEXT PRIMARY KEY, doc TEXT NOT NULL, secret BLOB);
CREATE TABLE IF NOT EXISTS devices (id TEXT PRIMARY KEY, doc TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS entities (entity_id TEXT PRIMARY KEY, doc TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS areas (area_id TEXT PRIMARY KEY, doc TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS last_states (entity_id TEXT PRIMARY KEY, doc TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    entity_id TEXT NOT NULL,
    state TEXT NOT NULL,
    attributes TEXT NOT NULL,
    last_changed REAL NOT NULL,
    last_updated REAL NOT NULL,
    state_changed INTEGER NOT NULL DEFAULT 1,
    context_id TEXT
);
CREATE INDEX IF NOT EXISTS history_entity_time ON history(entity_id, last_updated);
CREATE INDEX IF NOT EXISTS history_time ON history(last_updated);
CREATE TABLE IF NOT EXISTS automations (id TEXT PRIMARY KEY, kind TEXT NOT NULL, doc TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS refresh_tokens (id TEXT PRIMARY KEY, doc TEXT NOT NULL, secret BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS blobs (name TEXT PRIMARY KEY, secret BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS tasmota_measured (id TEXT PRIMARY KEY, doc TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS state_attributes (
    attributes_id INTEGER PRIMARY KEY AUTOINCREMENT,
    hash TEXT NOT NULL UNIQUE,
    shared_attrs TEXT NOT NULL
);
-- The command journal: every state-changing service call the hub executes, with who asked
-- (the Jarvis user or the actor: automation, script, scheduler, HomeKit bridge, an API token,
-- the mobile_app on a named phone) and from where (web, android-app, android-widget, voice,
-- Echo/satellite name, chat, raven, homekit). Kept permanently (no automatic purge): it is the
-- logbook's source of "who and from where" and each device's usage record.
CREATE TABLE IF NOT EXISTS device_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    time TEXT NOT NULL,
    domain TEXT NOT NULL,
    service TEXT NOT NULL,
    entity_ids TEXT NOT NULL,
    data_summary TEXT,
    context_id TEXT NOT NULL,
    origin TEXT NOT NULL,
    user TEXT NOT NULL,
    source_device TEXT,
    client TEXT,
    kind TEXT NOT NULL DEFAULT 'unknown',
    automation_id TEXT,
    automation_name TEXT,
    trigger TEXT,
    caller_address TEXT,
    token TEXT
);
CREATE INDEX IF NOT EXISTS device_events_time ON device_events(time);
CREATE INDEX IF NOT EXISTS device_events_user_time ON device_events(user, time);
CREATE INDEX IF NOT EXISTS device_events_domain_service ON device_events(domain, service);
CREATE INDEX IF NOT EXISTS device_events_context_id ON device_events(context_id, id DESC);
-- One row per (event, targeted entity) so "events for this entity" stays fast as the journal grows.
CREATE TABLE IF NOT EXISTS device_event_targets (
    event_id INTEGER NOT NULL,
    entity_id TEXT NOT NULL,
    PRIMARY KEY (event_id, entity_id)
);
CREATE INDEX IF NOT EXISTS device_event_targets_entity ON device_event_targets(entity_id, event_id);
-- Two journal rows that belong together (a relay pulse and the door sensor it opened, a camera
-- event and the clip it started). ``relation`` says which way: caused, observed, clipped.
CREATE TABLE IF NOT EXISTS device_event_links (
    event_id INTEGER NOT NULL,
    linked_event_id INTEGER NOT NULL,
    relation TEXT NOT NULL DEFAULT 'related',
    PRIMARY KEY (event_id, linked_event_id, relation)
);
CREATE INDEX IF NOT EXISTS device_event_links_linked ON device_event_links(linked_event_id);
-- Recordings that cover a physical event (the camera's own clips, or the hub's motion recorder).
CREATE TABLE IF NOT EXISTS device_event_clips (
    event_id INTEGER NOT NULL,
    camera_entity_id TEXT NOT NULL,
    clip TEXT NOT NULL,
    PRIMARY KEY (event_id, camera_entity_id, clip)
);
-- A sensor that has gone quiet (stuck) or only wakes on reconnects (dead); one admin notice each.
CREATE TABLE IF NOT EXISTS sensor_health (
    entity_id TEXT PRIMARY KEY,
    status TEXT NOT NULL,
    since TEXT NOT NULL,
    reason TEXT,
    notified_at TEXT,
    updated_at TEXT NOT NULL
);
"""

#: History rows read their attributes from the shared table when they name one (rows written since it came),
#: else from their own column (older rows, imported rows). Every reader selects through this.
HISTORY_ATTRS = "COALESCE(sa.shared_attrs, h.attributes)"
HISTORY_FROM = "history h LEFT JOIN state_attributes sa ON sa.attributes_id = h.attributes_id"
#: How many attribute hashes the writer remembers the row id of (a few thousand entities, most stable).
ATTR_CACHE_SIZE = 20000
#: A purge: rows looked up at a time, rows deleted in one transaction, and the least pause after each one.
#: SQLite's waiting writers look again every few milliseconds, so the pause is what lets them in.
PURGE_ROUND = 50000
PURGE_BATCH = 500
PURGE_PAUSE_S = 0.02


def canonical_attrs(attrs: dict[str, Any]) -> str:
    """The one spelling of a set of attributes, so equal sets share one ``state_attributes`` row."""
    return json.dumps(attrs, default=str, sort_keys=True, separators=(",", ":"))


def attrs_hash(canonical: str) -> str:
    return hashlib.blake2b(canonical.encode(), digest_size=16).hexdigest()


def _migrate(db: sqlite3.Connection) -> None:
    """Additive only: old history rows keep their own ``attributes`` and stay readable as they are."""
    cols = {r[1] for r in db.execute("PRAGMA table_info(history)").fetchall()}
    if "attributes_id" not in cols:
        db.execute("ALTER TABLE history ADD COLUMN attributes_id INTEGER")
    if "context_id" not in cols:
        db.execute("ALTER TABLE history ADD COLUMN context_id TEXT")
    # Partial: the existing rows (all NULL) cost nothing to index, and purging orphans stays an index lookup.
    db.execute("CREATE INDEX IF NOT EXISTS history_attributes_id ON history(attributes_id) "
               "WHERE attributes_id IS NOT NULL")
    db.execute("CREATE INDEX IF NOT EXISTS history_context ON history(context_id) "
               "WHERE context_id IS NOT NULL")
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    if "device_events" not in tables:
        db.executescript("""
        CREATE TABLE device_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            time TEXT NOT NULL,
            domain TEXT NOT NULL,
            service TEXT NOT NULL,
            entity_ids TEXT NOT NULL,
            data_summary TEXT,
            context_id TEXT NOT NULL,
            origin TEXT NOT NULL,
            user TEXT NOT NULL,
            source_device TEXT,
            client TEXT,
            kind TEXT NOT NULL DEFAULT 'unknown',
            automation_id TEXT,
            automation_name TEXT,
            trigger TEXT,
            caller_address TEXT,
            token TEXT
        );
        CREATE INDEX device_events_time ON device_events(time);
        CREATE INDEX device_events_user_time ON device_events(user, time);
        CREATE INDEX device_events_domain_service ON device_events(domain, service);
        CREATE INDEX device_events_context_id ON device_events(context_id, id DESC);
        CREATE TABLE device_event_targets (
            event_id INTEGER NOT NULL,
            entity_id TEXT NOT NULL,
            PRIMARY KEY (event_id, entity_id)
        );
        CREATE INDEX device_event_targets_entity ON device_event_targets(entity_id, event_id);
        CREATE TABLE device_event_links (
            event_id INTEGER NOT NULL,
            linked_event_id INTEGER NOT NULL,
            relation TEXT NOT NULL DEFAULT 'related',
            PRIMARY KEY (event_id, linked_event_id, relation)
        );
        CREATE INDEX device_event_links_linked ON device_event_links(linked_event_id);
        CREATE TABLE device_event_clips (
            event_id INTEGER NOT NULL,
            camera_entity_id TEXT NOT NULL,
            clip TEXT NOT NULL,
            PRIMARY KEY (event_id, camera_entity_id, clip)
        );
        CREATE TABLE sensor_health (
            entity_id TEXT PRIMARY KEY,
            status TEXT NOT NULL,
            since TEXT NOT NULL,
            reason TEXT,
            notified_at TEXT,
            updated_at TEXT NOT NULL
        );
        """)
    db.execute("CREATE INDEX IF NOT EXISTS device_events_context_id ON device_events(context_id, id DESC)")


def entity_matcher(entity_ids: list[str] | None = None, domains: list[str] | None = None,
                   globs: list[str] | None = None) -> Callable[[str], bool]:
    """A predicate over entity ids: named, in one of the domains, or matching one of the globs."""
    ids, doms, pats = set(entity_ids or ()), set(domains or ()), list(globs or ())

    def match(eid: str) -> bool:
        return eid in ids or eid.split(".", 1)[0] in doms or any(fnmatch.fnmatchcase(eid, p) for p in pats)

    return match


class SecretBox:
    """Seals with ``FERNET_KEY``; during a rotation also opens what ``FERNET_KEY_PREVIOUS`` sealed.

    ``previous`` is the raw ``FERNET_KEY_PREVIOUS`` value (comma separated); see
    services/common/fernet_keys.py and scripts/rotate_fernet_key.sh.
    """

    def __init__(self, key: str | None, previous: str | None = None) -> None:
        self._fernet = None
        if key:
            from services.common.fernet_keys import KeyRing

            self._fernet = KeyRing.from_values(key, previous)

    @property
    def enabled(self) -> bool:
        return self._fernet is not None

    def seal(self, value: Any) -> bytes:
        if self._fernet is None:
            raise RuntimeError("FERNET_KEY is not set; refusing to store device credentials unencrypted")
        return self._fernet.encrypt(json.dumps(value).encode())

    def open(self, blob: bytes | None) -> Any:
        if not blob:
            return {}
        if self._fernet is None:
            raise RuntimeError("FERNET_KEY is not set; cannot read stored device credentials")
        return json.loads(self._fernet.decrypt(blob))


def _doc(obj: Any) -> str:
    return json.dumps(asdict(obj), default=str)


def _load(cls: type, raw: str) -> Any:
    data = json.loads(raw)
    names = {f.name for f in fields(cls)}
    return cls(**{k: v for k, v in data.items() if k in names})


class Store:
    def __init__(self, path: str, fernet_key: str | None = None, fernet_key_previous: str | None = None) -> None:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self.path = path
        self.box = SecretBox(fernet_key, fernet_key_previous)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None, timeout=30.0)
        self._db.execute("PRAGMA busy_timeout=30000")
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=NORMAL")
        self._db.executescript(SCHEMA)
        _migrate(self._db)
        #: attribute hash -> state_attributes row id, shared by every connection that writes history.
        self._attr_ids: dict[str, int] = {}
        self._attr_lock = threading.Lock()
        #: The recorder's writer thread (recorder.py) when one runs; readers wait for what it holds.
        self.writer: Any = None
        #: Every kv pair as its JSON text. get_kv reads here (no lock, no database) and each reader gets
        #: its own copy, so a reader that changes what it got changes nobody else's setting.
        self._kv_cache: dict[str, str] = dict(self._db.execute("SELECT key, value FROM kv").fetchall())

    def connect(self) -> sqlite3.Connection:
        """Another connection to this file (the recorder's writer thread keeps its own)."""
        db = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None, timeout=30.0)
        db.execute("PRAGMA busy_timeout=30000")
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA synchronous=NORMAL")
        return db

    def _sync_writer(self) -> None:
        """Rows queued before a read are committed before it runs (a reader sees what it just caused)."""
        w = self.writer
        if w is not None:
            w.sync()

    def close(self) -> None:
        w, self.writer = self.writer, None
        if w is not None:
            w.stop()  # what the recorder still holds (restore states included) is committed first
        with self._lock:
            self._db.close()

    # -- generic ------------------------------------------------------------
    def _exec(self, sql: str, args: tuple = ()) -> sqlite3.Cursor:
        with self._lock:
            return self._db.execute(sql, args)

    def _fetchone(self, sql: str, args: tuple = ()) -> Any:
        with self._lock:
            return self._db.execute(sql, args).fetchone()

    def _fetchall(self, sql: str, args: tuple = ()) -> list[Any]:
        with self._lock:
            return self._db.execute(sql, args).fetchall()

    def get_kv(self, key: str, default: Any = None) -> Any:
        text = self._kv_cache.get(key)
        return default if text is None else json.loads(text)

    def set_kv(self, key: str, value: Any) -> None:
        text = json.dumps(value, default=str)
        with self._lock:  # both at once: two writers can never leave memory and disk with different values
            self._db.execute("INSERT OR REPLACE INTO kv(key, value) VALUES (?, ?)", (key, text))
            self._kv_cache[key] = text

    # -- registry -----------------------------------------------------------
    def save_config_entry(self, entry: ConfigEntry) -> None:
        public = asdict(entry)
        secret = public.pop("data")
        public["state"] = "not_loaded"
        public["reason"] = None
        public["needs"] = None
        self._exec("INSERT OR REPLACE INTO config_entries(entry_id, doc, secret) VALUES (?, ?, ?)",
                   (entry.entry_id, json.dumps(public, default=str), self.box.seal(secret)))

    def load_config_entries(self) -> list[ConfigEntry]:
        out = []
        for _eid, doc, secret in self._fetchall("SELECT entry_id, doc, secret FROM config_entries"):
            data = json.loads(doc)
            data["data"] = self.box.open(secret)
            out.append(_load(ConfigEntry, json.dumps(data)))
        return out

    def delete_config_entry(self, entry_id: str) -> None:
        self._exec("DELETE FROM config_entries WHERE entry_id=?", (entry_id,))

    def save_device(self, dev: DeviceEntry) -> None:
        self._exec("INSERT OR REPLACE INTO devices(id, doc) VALUES (?, ?)", (dev.id, _doc(dev)))

    def load_devices(self) -> list[DeviceEntry]:
        return [_load(DeviceEntry, r[0]) for r in self._fetchall("SELECT doc FROM devices")]

    def save_entity(self, ent: EntityEntry) -> None:
        self._exec("INSERT OR REPLACE INTO entities(entity_id, doc) VALUES (?, ?)", (ent.entity_id, _doc(ent)))

    def load_entities(self) -> list[EntityEntry]:
        return [_load(EntityEntry, r[0]) for r in self._fetchall("SELECT doc FROM entities")]

    def save_area(self, area: Area) -> None:
        self._exec("INSERT OR REPLACE INTO areas(area_id, doc) VALUES (?, ?)", (area.area_id, _doc(area)))

    def load_areas(self) -> list[Area]:
        return [_load(Area, r[0]) for r in self._fetchall("SELECT doc FROM areas")]

    def save_blob(self, name: str, value: Any) -> None:
        """A named secret (certificates, token stores) sealed like entry data."""
        self._exec("INSERT OR REPLACE INTO blobs(name, secret) VALUES (?, ?)", (name, self.box.seal(value)))

    def load_blob(self, name: str, default: Any = None) -> Any:
        row = self._fetchone("SELECT secret FROM blobs WHERE name=?", (name,))
        return self.box.open(row[0]) if row else default

    def save_refresh_token(self, token_id: str, public: dict[str, Any], jwt_key: str) -> None:
        self._exec("INSERT OR REPLACE INTO refresh_tokens(id, doc, secret) VALUES (?, ?, ?)",
                   (token_id, json.dumps(public, default=str), self.box.seal({"jwt_key": jwt_key})))

    def refresh_token(self, token_id: str) -> tuple[dict[str, Any], str] | None:
        row = self._fetchone("SELECT doc, secret FROM refresh_tokens WHERE id=?", (token_id,))
        if not row:
            return None
        return json.loads(row[0]), self.box.open(row[1])["jwt_key"]

    def count(self, table: str) -> int:
        assert table in {"config_entries", "devices", "entities", "areas", "history", "automations",
                         "device_events", "device_event_targets",
                         "refresh_tokens", "last_states", "blobs", "tasmota_measured"}
        return self._fetchone(f"SELECT COUNT(*) FROM {table}")[0]

    # -- Tasmota templates measured in this household (tasmota_measured.py) ----
    def save_measured_template(self, rec: dict[str, Any]) -> None:
        self._exec("INSERT OR REPLACE INTO tasmota_measured(id, doc) VALUES (?, ?)",
                   (rec["id"], json.dumps(rec, default=str)))

    def load_measured_templates(self) -> list[dict[str, Any]]:
        return [json.loads(r[0]) for r in self._fetchall("SELECT doc FROM tasmota_measured ORDER BY id")]

    def delete_measured_template(self, rec_id: str) -> bool:
        with self._lock:
            return self._db.execute("DELETE FROM tasmota_measured WHERE id=?", (rec_id,)).rowcount > 0

    # -- automations / scripts / scenes ---------------------------------------
    def save_automation(self, item_id: str, kind: str, doc: dict[str, Any]) -> None:
        self._exec("INSERT OR REPLACE INTO automations(id, kind, doc) VALUES (?, ?, ?)",
                   (f"{kind}:{item_id}", kind, json.dumps(doc, default=str)))

    def load_automations(self, kind: str) -> list[dict[str, Any]]:
        rows = self._fetchall("SELECT doc FROM automations WHERE kind=? ORDER BY id", (kind,))
        return [json.loads(r[0]) for r in rows]

    def delete_automation(self, item_id: str, kind: str) -> None:
        self._exec("DELETE FROM automations WHERE id=?", (f"{kind}:{item_id}",))

    # -- states and history -------------------------------------------------
    def save_last_state(self, state: State) -> None:
        self._exec("INSERT OR REPLACE INTO last_states(entity_id, doc) VALUES (?, ?)",
                   (state.entity_id, json.dumps(state.as_dict(), default=str)))

    def load_last_states(self) -> list[State]:
        return [State.from_dict(json.loads(r[0])) for r in self._fetchall("SELECT doc FROM last_states")]

    def record(self, state: State, state_changed: bool, attributes: dict[str, Any] | None = None) -> None:
        """One history row, written now on this connection. ``attributes`` are the recorded ones (default all)."""
        canonical = canonical_attrs(state.attributes if attributes is None else attributes)
        with self._lock:
            self.write_history(self._db, [(state.entity_id, state.state, canonical, attrs_hash(canonical),
                                           state.last_changed.timestamp(), state.last_updated.timestamp(),
                                           int(state_changed), state.context_id)])

    def attributes_id(self, db: sqlite3.Connection, canonical: str, digest: str) -> int:
        with self._attr_lock:
            got = self._attr_ids.get(digest)
        if got is not None:
            return got
        db.execute("INSERT OR IGNORE INTO state_attributes(hash, shared_attrs) VALUES (?, ?)", (digest, canonical))
        got = db.execute("SELECT attributes_id FROM state_attributes WHERE hash=?", (digest,)).fetchone()[0]
        with self._attr_lock:
            if len(self._attr_ids) >= ATTR_CACHE_SIZE:
                self._attr_ids.clear()
            self._attr_ids[digest] = got
        return got

    def write_history(self, db: sqlite3.Connection, rows: list[tuple[str, str, str, str, float, float, int, str | None]]) -> None:
        """Rows of (entity_id, state, canonical attributes, their hash, last_changed, last_updated,
        state_changed, context_id).

        The caller holds the connection (and any transaction). The row's own ``attributes`` column is left
        empty: the attributes live once in ``state_attributes``. ``context_id`` links a state change to the
        service call (and journal row) that caused it.
        """
        out = [(eid, st, self.attributes_id(db, canonical, digest), lc, lu, changed, context_id)
               for eid, st, canonical, digest, lc, lu, changed, context_id in rows]
        db.executemany("INSERT INTO history(entity_id, state, attributes, attributes_id, last_changed, "
                       "last_updated, state_changed, context_id) VALUES (?, ?, '', ?, ?, ?, ?, ?)", out)

    def forget_attribute_ids(self) -> None:
        """After orphaned attribute rows are deleted no cached id may be reused."""
        with self._attr_lock:
            self._attr_ids.clear()

    def history(self, entity_ids: list[str] | None, start: datetime, end: datetime | None = None,
                *, changes_only: bool = False, limit: int = 50000) -> list[dict[str, Any]]:
        return self.history_page(entity_ids, start, end, changes_only=changes_only, limit=limit)[0]

    def history_page(self, entity_ids: list[str] | None, start: datetime, end: datetime | None = None,
                     *, changes_only: bool = False, limit: int = 50000) -> tuple[list[dict[str, Any]], bool]:
        """Rows in ``[start, end]``, oldest first, and whether older rows were left out to stay under ``limit``.

        The newest rows are the ones kept: a window longer than ``limit`` rows loses its oldest part, never
        the hours a person is most likely looking at.
        """
        self._sync_writer()
        sql = (f"SELECT h.entity_id, h.state, {HISTORY_ATTRS}, h.last_changed, h.last_updated, h.context_id "
               f"FROM {HISTORY_FROM} WHERE h.last_updated >= ?")
        args: list[Any] = [start.timestamp()]
        if end is not None:
            sql += " AND h.last_updated <= ?"
            args.append(end.timestamp())
        if entity_ids:
            sql += f" AND h.entity_id IN ({','.join('?' * len(entity_ids))})"
            args.extend(entity_ids)
        if changes_only:
            sql += " AND h.state_changed = 1"
        sql += " ORDER BY h.last_updated DESC LIMIT ?"
        args.append(limit + 1)
        rows = self._fetchall(sql, tuple(args))
        truncated = len(rows) > limit
        return [self._history_row(*r) for r in reversed(rows[:limit])], truncated

    def states_at(self, entity_ids: list[str], when: datetime) -> dict[str, dict[str, Any]]:
        """Each entity's last recorded state before ``when`` (HA's start-time state); entities with none are left out."""
        self._sync_writer()
        out: dict[str, dict[str, Any]] = {}
        sql = (f"SELECT h.entity_id, h.state, {HISTORY_ATTRS}, h.last_changed, h.last_updated FROM {HISTORY_FROM} "
               "WHERE h.entity_id = ? AND h.last_updated < ? ORDER BY h.last_updated DESC, h.id DESC LIMIT 1")
        for eid in dict.fromkeys(entity_ids):
            row = self._fetchone(sql, (eid, when.timestamp()))
            if row is not None:
                out[eid] = self._history_row(*row)
        return out

    @staticmethod
    def _history_row(eid: str, st: str, attrs: str, lc: float, lu: float,
                     context_id: str | None = None) -> dict[str, Any]:
        return {
            "entity_id": eid, "state": st, "attributes": json.loads(attrs) if attrs else {},
            "last_changed": datetime.fromtimestamp(lc, UTC).isoformat(),
            "last_updated": datetime.fromtimestamp(lu, UTC).isoformat(),
            "context_id": context_id,
        }

    def _using(self, db: sqlite3.Connection | None) -> tuple[sqlite3.Connection, Any]:
        """The connection to run on: the caller's own (the writer thread's, unlocked) or this store's, locked."""
        return (db, contextlib.nullcontext()) if db is not None else (self._db, self._lock)

    def _delete_history(self, where: str, args: tuple, db: sqlite3.Connection | None) -> int:
        """History rows matching ``where`` go, with the attribute rows only they named.

        A few hundred at a time, giving way after each: SQLite lets one connection write at a time, and a
        writer on the event loop that waits for a long delete holds up every light and lock in the house.
        Only the attributes of the deleted rows are looked up; no pass over the whole table is needed.
        """
        conn, lock = self._using(db)
        removed = 0
        while True:
            with lock:
                found = conn.execute(f"SELECT id, attributes_id FROM history WHERE {where} LIMIT {PURGE_ROUND}",
                                     args).fetchall()
            for i in range(0, len(found), PURGE_BATCH):
                batch = found[i:i + PURGE_BATCH]
                attrs = sorted({a for _id, a in batch if a is not None})
                began = time.monotonic()
                with lock:
                    conn.execute("BEGIN IMMEDIATE")
                    try:
                        removed += conn.execute("DELETE FROM history WHERE id IN (SELECT value FROM json_each(?))",
                                                (json.dumps([r[0] for r in batch]),)).rowcount
                        dropped = conn.execute(
                            "DELETE FROM state_attributes WHERE attributes_id IN (SELECT value FROM json_each(?)) "
                            "AND NOT EXISTS (SELECT 1 FROM history h WHERE h.attributes_id = state_attributes.attributes_id)",
                            (json.dumps(attrs),)).rowcount
                        if dropped:
                            self.forget_attribute_ids()
                        conn.execute("COMMIT")
                    except Exception:
                        conn.execute("ROLLBACK")
                        raise
                time.sleep(max(PURGE_PAUSE_S, time.monotonic() - began))
            if len(found) < PURGE_ROUND:
                return removed

    def prune_history(self, keep_days: float, db: sqlite3.Connection | None = None, *,
                      keep_entities: set[str] | None = None,
                      keep_entities_days: float | None = None) -> int:
        """Rows older than ``keep_days`` go, with the attribute rows nothing names any more.

        ``keep_entities`` (covers, locks, door sensors, alarms) are kept longer: their rows go only
        when older than ``keep_entities_days`` (None: never). That keeps a device timeline as long as
        the command journal it is read with (the spec's retention rule).
        """
        now = datetime.now(UTC)
        cutoff = (now - timedelta(days=keep_days)).timestamp()
        protected = json.dumps(sorted(e for e in (keep_entities or ()) if e))
        n = self._delete_history("last_updated < ? AND entity_id NOT IN (SELECT value FROM json_each(?))",
                                 (cutoff, protected), db)
        if keep_entities_days is not None:
            device_cutoff = (now - timedelta(days=max(0.0, keep_entities_days))).timestamp()
            n += self._delete_history("last_updated < ? AND entity_id IN (SELECT value FROM json_each(?))",
                                      (device_cutoff, protected), db)
        return n

    def purge_entities(self, match: Callable[[str], bool], keep_days: float = 0,
                       db: sqlite3.Connection | None = None) -> int:
        """Rows of every entity ``match(entity_id)`` accepts, older than ``keep_days`` (0: all of them)."""
        cutoff = (datetime.now(UTC) - timedelta(days=keep_days)).timestamp()
        conn, lock = self._using(db)
        with lock:
            ids = [r[0] for r in conn.execute("SELECT DISTINCT entity_id FROM history").fetchall() if match(r[0])]
        if not ids:
            return 0
        return self._delete_history("last_updated < ? AND entity_id IN (SELECT value FROM json_each(?))",
                                    (cutoff, json.dumps(ids)), db)

    def count_history(self, entity_ids: list[str]) -> int:
        """How many history rows these entities have (a deletion preview)."""
        self._sync_writer()
        n = 0
        ids = sorted(set(entity_ids))
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            n += self._fetchone(f"SELECT COUNT(*) FROM history WHERE entity_id IN ({','.join('?' * len(chunk))})",
                                tuple(chunk))[0]
        return n

    def repack(self, db: sqlite3.Connection | None = None) -> None:
        """Give the space deleted rows held back to the disk (HA's ``repack``). Locks the file while it runs."""
        conn, lock = self._using(db)
        with lock:
            conn.execute("VACUUM")
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")

    def size_report(self, now: datetime | None = None, days: int = 7) -> dict[str, Any]:
        """How big the recorder is and what fills it: rows per day (UTC) and the busiest entities of the last day."""
        self._sync_writer()
        now = now or datetime.now(UTC)
        db_bytes = os.path.getsize(self.path) if os.path.exists(self.path) else 0
        wal = self.path + "-wal"
        wal_bytes = os.path.getsize(wal) if os.path.exists(wal) else 0
        since = (now - timedelta(days=days)).timestamp()
        day_ago = (now - timedelta(days=1)).timestamp()
        page_size = self._fetchone("PRAGMA page_size")[0]
        free = self._fetchone("PRAGMA freelist_count")[0] * page_size
        per_day = self._fetchall("SELECT date(last_updated, 'unixepoch') d, COUNT(*) FROM history WHERE last_updated >= ? "
                    "GROUP BY d ORDER BY d", (since,))
        top = self._fetchall("SELECT entity_id, COUNT(*) c FROM history WHERE last_updated >= ? GROUP BY entity_id "
                "ORDER BY c DESC, entity_id LIMIT 10", (day_ago,))
        oldest = self._fetchone("SELECT MIN(last_updated) FROM history")[0]
        return {
            "db_bytes": db_bytes, "wal_bytes": wal_bytes, "free_bytes": free,
            "history_rows": self._fetchone("SELECT COUNT(*) FROM history")[0],
            "legacy_attribute_rows": self._fetchone("SELECT COUNT(*) FROM history WHERE attributes_id IS NULL")[0],
            "state_attributes_rows": self._fetchone("SELECT COUNT(*) FROM state_attributes")[0],
            "oldest": datetime.fromtimestamp(oldest, UTC).isoformat() if oldest is not None else None,
            "rows_per_day": [{"day": d, "rows": n} for d, n in per_day],
            "rows_last_24h": self._fetchone("SELECT COUNT(*) FROM history WHERE last_updated >= ?", (day_ago,))[0],
            "top_entities_24h": [{"entity_id": e, "rows": n} for e, n in top],
        }

    def import_history_rows(self, rows: list[tuple[str, str, str, float, float]]) -> None:
        with self._lock:
            self._db.execute("BEGIN")
            try:
                self._db.executemany(
                    "INSERT INTO history(entity_id, state, attributes, last_changed, last_updated, state_changed) "
                    "VALUES (?, ?, ?, ?, ?, 1)", rows)
                self._db.execute("COMMIT")
            except Exception:
                self._db.execute("ROLLBACK")
                raise

    # -- command journal: every state-changing service call, who asked, from where ----------------
    def append_device_event(self, *,
                            time: str,
                            domain: str,
                            service: str,
                            entity_ids: str,
                            data_summary: str | None,
                            context_id: str,
                            origin: str,
                            user: str,
                            source_device: str | None = None,
                            client: str | None = None,
                            kind: str = "unknown",
                            automation_id: str | None = None,
                            automation_name: str | None = None,
                            trigger: str | None = None,
                            caller_address: str | None = None,
                            token: str | None = None) -> int:
        """Write one journal row for a state-changing service call and return its id."""
        with self._lock:
            return self._db.execute(
                "INSERT INTO device_events(time, domain, service, entity_ids, data_summary, context_id, "
                "origin, user, source_device, client, kind, automation_id, automation_name, trigger, "
                "caller_address, token) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (time, domain, service, entity_ids, data_summary, context_id, origin, user,
                 source_device, client, kind, automation_id, automation_name, trigger,
                 caller_address, token)).lastrowid

    def link_event_targets(self, event_id: int, entity_ids: list[str]) -> None:
        """Tag one journal row with every entity it targets (fast per-entity lookups)."""
        if not entity_ids:
            return
        with self._lock:
            self._db.execute("BEGIN")
            try:
                self._db.executemany(
                    "INSERT OR IGNORE INTO device_event_targets(event_id, entity_id) VALUES (?, ?)",
                    [(event_id, eid) for eid in entity_ids])
                self._db.execute("COMMIT")
            except Exception:
                self._db.execute("ROLLBACK")
                raise

    def link_events(self, event_id: int, linked_event_ids: list[int], relation: str = "related") -> None:
        """Relate journal rows that describe one happening (a relay pulse and the door it opened)."""
        pairs = [(event_id, int(other), relation) for other in linked_event_ids if int(other) != int(event_id)]
        if not pairs:
            return
        with self._lock:
            self._db.execute("BEGIN")
            try:
                self._db.executemany(
                    "INSERT OR IGNORE INTO device_event_links(event_id, linked_event_id, relation) VALUES (?, ?, ?)",
                    pairs)
                self._db.execute("COMMIT")
            except Exception:
                self._db.execute("ROLLBACK")
                raise

    def event_links(self, event_ids: list[int]) -> dict[int, list[dict[str, Any]]]:
        """``{event id: [{id, relation, ...the other row}]}`` for the given rows, both directions."""
        ids = sorted({int(i) for i in event_ids})
        if not ids:
            return {}
        out: dict[int, list[dict[str, Any]]] = {}
        for i in range(0, len(ids), 400):
            chunk = ids[i:i + 400]
            marks = ",".join("?" * len(chunk))
            rows = self._fetchall(
                "SELECT l.event_id, l.linked_event_id, l.relation, "
                "de.id, de.time, de.domain, de.service, de.entity_ids, de.data_summary, de.context_id, "
                "de.origin, de.user, de.source_device, de.client, de.kind, de.automation_id, "
                "de.automation_name, de.trigger, de.caller_address, de.token "
                "FROM device_event_links l JOIN device_events de ON de.id = l.linked_event_id "
                f"WHERE l.event_id IN ({marks})", tuple(chunk))
            for r in rows:
                out.setdefault(r[0], []).append({"relation": r[2], **self._device_event_row(*r[3:])})
            rows = self._fetchall(
                "SELECT l.linked_event_id, l.event_id, l.relation, "
                "de.id, de.time, de.domain, de.service, de.entity_ids, de.data_summary, de.context_id, "
                "de.origin, de.user, de.source_device, de.client, de.kind, de.automation_id, "
                "de.automation_name, de.trigger, de.caller_address, de.token "
                "FROM device_event_links l JOIN device_events de ON de.id = l.event_id "
                f"WHERE l.linked_event_id IN ({marks})", tuple(chunk))
            for r in rows:
                out.setdefault(r[0], []).append({"relation": r[2], **self._device_event_row(*r[3:])})
        return out

    def link_clip(self, event_id: int, camera_entity_id: str, clip: dict[str, Any]) -> None:
        self._exec("INSERT OR IGNORE INTO device_event_clips(event_id, camera_entity_id, clip) VALUES (?, ?, ?)",
                   (event_id, camera_entity_id, json.dumps(clip, default=str, sort_keys=True)))

    def event_clips(self, event_ids: list[int]) -> dict[int, list[dict[str, Any]]]:
        ids = sorted({int(i) for i in event_ids})
        out: dict[int, list[dict[str, Any]]] = {}
        for i in range(0, len(ids), 400):
            chunk = ids[i:i + 400]
            marks = ",".join("?" * len(chunk))
            rows = self._fetchall(
                f"SELECT event_id, camera_entity_id, clip FROM device_event_clips WHERE event_id IN ({marks})",
                tuple(chunk))
            for eid, camera, raw in rows:
                try:
                    clip = json.loads(raw)
                except ValueError:
                    clip = {"raw": raw}
                out.setdefault(eid, []).append({"camera_entity_id": camera, **clip})
        return out

    def set_sensor_health(self, entity_id: str, status: str, since: str, reason: str | None,
                          notified_at: str | None = None) -> None:
        self._exec("INSERT OR REPLACE INTO sensor_health(entity_id, status, since, reason, notified_at, updated_at) "
                   "VALUES (?, ?, ?, ?, ?, ?)",
                   (entity_id, status, since, reason, notified_at, datetime.now(UTC).isoformat()))

    def clear_sensor_health(self, entity_id: str) -> None:
        self._exec("DELETE FROM sensor_health WHERE entity_id = ?", (entity_id,))

    def sensor_health(self, entity_id: str) -> dict[str, Any] | None:
        row = self._fetchone("SELECT entity_id, status, since, reason, notified_at, updated_at FROM sensor_health "
                         "WHERE entity_id = ?", (entity_id,))
        return self._sensor_health_row(*row) if row is not None else None

    def all_sensor_health(self) -> dict[str, dict[str, Any]]:
        rows = self._fetchall("SELECT entity_id, status, since, reason, notified_at, updated_at FROM sensor_health")
        return {r[0]: self._sensor_health_row(*r) for r in rows}

    @staticmethod
    def _sensor_health_row(entity_id: str, status: str, since: str, reason: str | None,
                           notified_at: str | None, updated_at: str) -> dict[str, Any]:
        return {"entity_id": entity_id, "status": status, "since": since, "reason": reason,
                "notified_at": notified_at, "updated_at": updated_at}

    def has_recent_command(self, entity_id: str, *, within_s: float, before: str | None = None) -> bool:
        """True when a command targeted this entity within ``within_s`` seconds of ``before`` (or now)."""
        ref = before or datetime.now(UTC).isoformat()
        try:
            ref_dt = datetime.fromisoformat(ref)
            if ref_dt.tzinfo is None:
                ref_dt = ref_dt.replace(tzinfo=UTC)
        except (TypeError, ValueError):
            return False
        start = (ref_dt - timedelta(seconds=max(0.0, within_s))).isoformat()
        row = self._fetchone(
            "SELECT 1 FROM device_event_targets t JOIN device_events de ON de.id = t.event_id "
            "WHERE t.entity_id = ? AND de.time >= ? AND de.time <= ? AND de.origin != 'device' LIMIT 1",
            (entity_id, start, ref_dt.isoformat()))
        return row is not None

    def recent_commands(self, entity_id: str, *, within_s: float, before: str | None = None) -> list[dict[str, Any]]:
        """Command rows targeting this entity within the window, newest first."""
        ref = before or datetime.now(UTC).isoformat()
        try:
            ref_dt = datetime.fromisoformat(ref)
            if ref_dt.tzinfo is None:
                ref_dt = ref_dt.replace(tzinfo=UTC)
        except (TypeError, ValueError):
            return []
        start = (ref_dt - timedelta(seconds=max(0.0, within_s))).isoformat()
        rows = self._fetchall(
            "SELECT de.id, de.time, de.domain, de.service, de.entity_ids, de.data_summary, de.context_id, "
            "de.origin, de.user, de.source_device, de.client, de.kind, de.automation_id, "
            "de.automation_name, de.trigger, de.caller_address, de.token "
            "FROM device_event_targets t JOIN device_events de ON de.id = t.event_id "
            "WHERE t.entity_id = ? AND de.time >= ? AND de.time <= ? AND de.origin != 'device' "
            "ORDER BY de.time DESC LIMIT 20",
            (entity_id, start, ref_dt.isoformat()))
        return [self._device_event_row(*r) for r in rows]

    def device_events_page(self,
                           entity_id: str | None = None,
                           domain: str | None = None,
                           service: str | None = None,
                           user: str | None = None,
                           kind: str | None = None,
                           origin: str | None = None,
                           means: str | None = None,
                           start: str | None = None,
                           end: str | None = None,
                           limit: int = 100,
                           offset: int = 0) -> tuple[list[dict[str, Any]], bool]:
        """Paged journal rows, newest first. Optional per-entity (via targets) or broad filters."""
        self._sync_writer()
        sql = ("SELECT de.id, de.time, de.domain, de.service, de.entity_ids, de.data_summary, "
               "de.context_id, de.origin, de.user, de.source_device, de.client, de.kind, "
               "de.automation_id, de.automation_name, de.trigger, de.caller_address, de.token "
               "FROM device_events de")
        args: list[Any] = []
        if entity_id is not None:
            sql += (" JOIN device_event_targets det ON det.event_id = de.id WHERE det.entity_id = ?")
            args.append(entity_id)
        else:
            sql += " WHERE 1=1"
        if domain is not None:
            sql += " AND de.domain = ?"
            args.append(domain)
        if service is not None:
            sql += " AND de.service = ?"
            args.append(service)
        if user is not None:
            sql += " AND de.user = ?"
            args.append(user)
        if kind is not None:
            sql += " AND de.kind = ?"
            args.append(kind)
        if origin is not None:
            sql += " AND de.origin = ?"
            args.append(origin)
        if means is not None:
            sql += " AND COALESCE(NULLIF(de.client, ''), de.origin, 'unknown') = ?"
            args.append(means)
        if start is not None:
            sql += " AND de.time >= ?"
            args.append(start)
        if end is not None:
            sql += " AND de.time <= ?"
            args.append(end)
        sql += " ORDER BY de.id DESC LIMIT ? OFFSET ?"
        args.extend([limit + 1, offset])
        rows = self._fetchall(sql, tuple(args))
        truncated = len(rows) > limit
        out = [self._device_event_row(*r) for r in rows[:limit]]
        return out, truncated

    def device_events_export(self,
                             entity_id: str | None = None,
                             start: str | None = None,
                             end: str | None = None) -> list[dict[str, Any]]:
        """All matching journal rows (admin export, CSV/JSON friendly), oldest first."""
        self._sync_writer()
        sql = ("SELECT de.id, de.time, de.domain, de.service, de.entity_ids, de.data_summary, de.context_id, "
               "de.origin, de.user, de.source_device, de.client, de.kind, de.automation_id, "
               "de.automation_name, de.trigger, de.caller_address, de.token FROM device_events de")
        args: list[Any] = []
        if entity_id is not None:
            sql += " JOIN device_event_targets det ON det.event_id = de.id WHERE det.entity_id = ?"
            args.append(entity_id)
        else:
            sql += " WHERE 1=1"
        if start is not None:
            sql += " AND de.time >= ?"
            args.append(start)
        if end is not None:
            sql += " AND de.time <= ?"
            args.append(end)
        sql += " ORDER BY de.id ASC"
        rows = self._fetchall(sql, tuple(args))
        return [self._device_event_row(*r) for r in rows]

    def prune_device_events(self, before: str) -> int:
        """Admin-only explicit prune: drop journal rows older than ``before`` (ISO time string).
        Returns how many rows were removed. Nothing is pruned automatically."""
        conn, lock = self._using(None)
        with lock:
            conn.execute("BEGIN")
            try:
                n = conn.execute("DELETE FROM device_events WHERE time < ?", (before,)).rowcount
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        return n

    def device_events_for_entities(self, entity_ids: list[str], *, start: str | None = None,
                                   end: str | None = None, limit: int = 2000) -> list[dict[str, Any]]:
        """Journal rows that targeted any of these entities, newest first (the timeline's spine)."""
        ids = sorted({e for e in entity_ids if e})
        if not ids:
            return []
        self._sync_writer()
        out: dict[int, dict[str, Any]] = {}
        for i in range(0, len(ids), 400):
            chunk = ids[i:i + 400]
            marks = ",".join("?" * len(chunk))
            sql = ("SELECT DISTINCT de.id, de.time, de.domain, de.service, de.entity_ids, de.data_summary, "
                   "de.context_id, de.origin, de.user, de.source_device, de.client, de.kind, "
                   "de.automation_id, de.automation_name, de.trigger, de.caller_address, de.token "
                   "FROM device_event_targets det JOIN device_events de ON de.id = det.event_id "
                   f"WHERE det.entity_id IN ({marks})")
            args: list[Any] = list(chunk)
            if start is not None:
                sql += " AND de.time >= ?"
                args.append(start)
            if end is not None:
                sql += " AND de.time <= ?"
                args.append(end)
            sql += " ORDER BY de.id DESC LIMIT ?"
            args.append(limit)
            for r in self._fetchall(sql, tuple(args)):
                out[int(r[0])] = self._device_event_row(*r)
        return sorted(out.values(), key=lambda r: r["time"], reverse=True)[:limit]

    def device_usage(self, entity_id: str | list[str], *, user: str | None = None, means: str | None = None,
                     start: str | None = None, end: str | None = None) -> dict[str, Any]:
        """Per-device usage summary from the same journal: who used it, how, and when.

        ``entity_id`` is one entity or every entity of a device. ``user``, ``means`` (client kind)
        and ``start``/``end`` narrow the rows the summary and the timeline are built from; the
        7/30 day counts stay relative to now.
        """
        ids = [entity_id] if isinstance(entity_id, str) else list(entity_id)
        rows: list[dict[str, Any]] = []
        for eid in ids:
            rows.extend(self.device_events_page(entity_id=eid, user=user, means=means,
                                               start=start, end=end, limit=100000)[0])
        rows.sort(key=lambda r: r["time"], reverse=True)
        usage: dict[str, Any] = {
            "entity_id": ids[0] if len(ids) == 1 else None,
            "entity_ids": ids,
            "uses": len(rows),
            "last_used": None,
            "last_used_by": None,
            "last_used_means": None,
            "uses_by_person": {},
            "uses_by_means": {},
            "uses_by_person_7d": {},
            "uses_by_person_30d": {},
            "uses_by_means_7d": {},
            "uses_by_means_30d": {},
            "recent": [],
        }
        now = datetime.now(UTC)
        d7 = now - timedelta(days=7)
        d30 = now - timedelta(days=30)
        latest: datetime | None = None
        for r in rows:
            t = r["time"]
            try:
                ts: datetime | None = datetime.fromisoformat(t)
            except (TypeError, ValueError):
                ts = None
            if ts is not None and ts.tzinfo is None:
                ts = ts.replace(tzinfo=UTC)
            who = r["user"] or "unknown"
            how = r["client"] or r["origin"] or "unknown"
            usage["uses_by_person"][who] = usage["uses_by_person"].get(who, 0) + 1
            usage["uses_by_means"][how] = usage["uses_by_means"].get(how, 0) + 1
            if ts is not None and ts >= d7:
                usage["uses_by_person_7d"][who] = usage["uses_by_person_7d"].get(who, 0) + 1
                usage["uses_by_means_7d"][how] = usage["uses_by_means_7d"].get(how, 0) + 1
            if ts is not None and ts >= d30:
                usage["uses_by_person_30d"][who] = usage["uses_by_person_30d"].get(who, 0) + 1
                usage["uses_by_means_30d"][how] = usage["uses_by_means_30d"].get(how, 0) + 1
            if latest is None or (ts is not None and ts > latest):
                latest = ts
                usage["last_used"] = t
                usage["last_used_by"] = who
                usage["last_used_means"] = how
        usage["recent"] = rows[:20]
        return usage

    def device_event_for_context(self, context_id: str) -> dict[str, Any] | None:
        """The journal row (if any) that caused a state change identified by context_id."""
        row = self._fetchone(
            "SELECT de.id, de.time, de.domain, de.service, de.entity_ids, de.data_summary, "
            "de.context_id, de.origin, de.user, de.source_device, de.client, de.kind, "
            "de.automation_id, de.automation_name, de.trigger, de.caller_address, de.token "
            "FROM device_events de WHERE de.context_id = ? ORDER BY de.id DESC LIMIT 1",
            (context_id,))
        return self._device_event_row(*row) if row is not None else None

    def device_events_for_contexts(self, context_ids: Iterable[str] | None) -> dict[str, dict[str, Any]]:
        """Return newest (MAX(id)) journal row per context_id, in chunks of 400."""
        if not context_ids:
            return {}
        ids = [c for c in dict.fromkeys(context_ids) if c]
        if not ids:
            return {}
        out: dict[str, dict[str, Any]] = {}
        sql = ("SELECT de.id, de.time, de.domain, de.service, de.entity_ids, de.data_summary, "
               "de.context_id, de.origin, de.user, de.source_device, de.client, de.kind, "
               "de.automation_id, de.automation_name, de.trigger, de.caller_address, de.token "
               "FROM device_events de WHERE de.context_id IN ({}) ORDER BY de.id DESC")
        for i in range(0, len(ids), 400):
            chunk = ids[i:i + 400]
            marks = ",".join("?" * len(chunk))
            rows = self._fetchall(sql.format(marks), tuple(chunk))
            for r in rows:
                ctx = r[6]
                if ctx not in out:
                    out[ctx] = self._device_event_row(*r)
        return out

    @staticmethod
    def _device_event_row(eid: int, time: str, domain: str, service: str, entity_ids: str,
                          data_summary: str | None, context_id: str, origin: str, user: str,
                          source_device: str | None, client: str | None, kind: str,
                          automation_id: str | None, automation_name: str | None,
                          trigger: str | None, caller_address: str | None,
                          token: str | None) -> dict[str, Any]:
        return {
            "id": eid, "time": time, "domain": domain, "service": service,
            "entity_ids": entity_ids.split(",") if entity_ids else [],
            "data_summary": data_summary, "context_id": context_id, "origin": origin,
            "user": user, "source_device": source_device, "client": client, "kind": kind,
            "automation_id": automation_id, "automation_name": automation_name,
            "trigger": trigger, "caller_address": caller_address, "token": token,
        }


def monotonic() -> float:
    return time.monotonic()
