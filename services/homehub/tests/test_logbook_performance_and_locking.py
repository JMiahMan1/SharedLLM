"""Performance and locking tests for the logbook: index, batched lookup, and zero SQLite errors under concurrency."""
from __future__ import annotations

import sqlite3
import threading
import time
from datetime import UTC, datetime, timedelta

import pytest

from services.homehub.store import Store


def test_device_events_context_id_index_created_on_fresh_store(tmp_path):
    """Fresh Store has the device_events_context_id index."""
    store = Store(str(tmp_path / "fresh.db"))
    try:
        indexes = store._fetchall(
            "SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='device_events'")
        index_names = {r[0] for r in indexes}
        assert "device_events_context_id" in index_names
    finally:
        store.close()


def test_device_events_context_id_index_created_by_migrate_on_existing_db(tmp_path):
    """_migrate creates the index on a pre-existing DB that has device_events without it."""
    # Create a DB with device_events table but no context_id index
    path = str(tmp_path / "preexisting.db")
    db = sqlite3.connect(path)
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
    """)
    db.commit()
    db.close()

    # Opening Store should run _migrate and add the index
    store = Store(path)
    try:
        indexes = store._fetchall(
            "SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='device_events'")
        index_names = {r[0] for r in indexes}
        assert "device_events_context_id" in index_names
    finally:
        store.close()


def test_device_events_for_contexts_returns_newest_per_context(tmp_path):
    """device_events_for_contexts returns the highest-id row per context_id."""
    store = Store(str(tmp_path / "ctx.db"))
    try:
        now = datetime.now(UTC).isoformat()
        # Insert three events for context A (ids 1,2,3) and two for context B (ids 4,5)
        store.append_device_event(time=now, domain="light", service="turn_on",
                                  entity_ids="light.a", data_summary=None, context_id="ctx-A",
                                  origin="user", user="u1")
        store.append_device_event(time=now, domain="light", service="turn_off",
                                  entity_ids="light.a", data_summary=None, context_id="ctx-A",
                                  origin="user", user="u1")
        store.append_device_event(time=now, domain="switch", service="turn_on",
                                  entity_ids="switch.b", data_summary=None, context_id="ctx-A",
                                  origin="user", user="u1")
        store.append_device_event(time=now, domain="light", service="turn_on",
                                  entity_ids="light.c", data_summary=None, context_id="ctx-B",
                                  origin="user", user="u2")
        store.append_device_event(time=now, domain="light", service="turn_off",
                                  entity_ids="light.c", data_summary=None, context_id="ctx-B",
                                  origin="user", user="u2")

        result = store.device_events_for_contexts(["ctx-A", "ctx-B"])
        assert set(result.keys()) == {"ctx-A", "ctx-B"}
        # For ctx-A, the newest (highest id) is the third insert (switch.turn_on)
        assert result["ctx-A"]["domain"] == "switch"
        assert result["ctx-A"]["service"] == "turn_on"
        # For ctx-B, the newest is the fifth insert (light.turn_off)
        assert result["ctx-B"]["domain"] == "light"
        assert result["ctx-B"]["service"] == "turn_off"
    finally:
        store.close()


def test_device_events_for_contexts_handles_empty_input(tmp_path):
    """Empty or all-empty input returns empty dict immediately."""
    store = Store(str(tmp_path / "empty.db"))
    try:
        assert store.device_events_for_contexts([]) == {}
        assert store.device_events_for_contexts(["", "  "]) == {}
        assert store.device_events_for_contexts(None) == {}
    finally:
        store.close()


def test_device_events_for_contexts_chunks_over_400(tmp_path):
    """More than 400 context_ids are queried in chunks without error."""
    store = Store(str(tmp_path / "chunk.db"))
    try:
        now = datetime.now(UTC).isoformat()
        # Insert 500 distinct context_ids
        for i in range(500):
            store.append_device_event(time=now, domain="light", service="turn_on",
                                      entity_ids=f"light.{i}", data_summary=None, context_id=f"ctx-{i}",
                                      origin="user", user="u1")
        contexts = [f"ctx-{i}" for i in range(500)]
        result = store.device_events_for_contexts(contexts)
        assert len(result) == 500
        for i in range(500):
            assert f"ctx-{i}" in result
            assert result[f"ctx-{i}"]["entity_ids"] == [f"light.{i}"]
    finally:
        store.close()


def test_concurrent_stress_no_sqlite_errors(tmp_path):
    """
    Concurrent threads doing append_device_event, link_event_targets, history_page,
    and device_events_for_contexts on one Store raise ZERO sqlite3.DatabaseError/OperationalError.
    """
    store = Store(str(tmp_path / "stress.db"))
    errors: list[Exception] = []
    error_lock = threading.Lock()

    def writer():
        try:
            for i in range(200):
                now = datetime.now(UTC).isoformat()
                eid = store.append_device_event(
                    time=now, domain="light", service="turn_on",
                    entity_ids=f"light.{i}", data_summary=None, context_id=f"ctx-{i}",
                    origin="user", user="u1")
                store.link_event_targets(eid, [f"light.{i}", f"switch.{i}"])
                time.sleep(0.001)
        except Exception as e:
            with error_lock:
                errors.append(e)

    def linker():
        try:
            for i in range(200):
                store.link_events(i + 1, [i + 2] if i < 199 else [], "related")
                time.sleep(0.001)
        except Exception as e:
            with error_lock:
                errors.append(e)

    def reader_history():
        try:
            for _ in range(100):
                store.history_page(None, datetime.now(UTC) - timedelta(days=1), limit=50)
                time.sleep(0.001)
        except Exception as e:
            with error_lock:
                errors.append(e)

    def reader_contexts():
        try:
            for _ in range(100):
                store.device_events_for_contexts([f"ctx-{i}" for i in range(200)])
                time.sleep(0.001)
        except Exception as e:
            with error_lock:
                errors.append(e)

    threads = [
        threading.Thread(target=writer),
        threading.Thread(target=writer),
        threading.Thread(target=linker),
        threading.Thread(target=reader_history),
        threading.Thread(target=reader_contexts),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    # Check for any sqlite3 errors
    sqlite_errors = [e for e in errors if isinstance(e, (sqlite3.DatabaseError, sqlite3.OperationalError))]
    assert not sqlite_errors, f"SQLite errors occurred: {sqlite_errors}"
    assert not errors, f"Unexpected errors: {errors}"

    store.close()


@pytest.mark.asyncio
async def test_logbook_multi_entity_filters_and_batched_attribution(monkeypatch):
    """GET /api/logbook with entity_ids=light.a,light.b filters to those entities,
    returns command-journal attribution, and calls device_events_for_contexts once."""
    import tempfile

    from fastapi.testclient import TestClient

    from services.homehub.api import build_app
    from services.homehub.auth import Auth
    from services.homehub.core import ConfigEntry, DeviceEntry, EntityEntry, Hub
    from services.homehub.runtime import Runtime

    with tempfile.TemporaryDirectory() as tmpdir:
        store = Store(f"{tmpdir}/hub.db")
        hub = Hub()
        hub.store = store
        entry = ConfigEntry("e1", "fake", "Fake", data={})
        hub.config_entries["e1"] = entry
        hub.devices["d1"] = DeviceEntry(id="d1", name="Dev", area_id=None, config_entries=["e1"])
        for eid in ("light.a", "light.b", "light.c"):
            hub.entities[eid] = EntityEntry(entity_id=eid, platform="fake", unique_id=eid,
                                            config_entry_id="e1", device_id="d1")
        auth = Auth(store, "secret")
        runtime = Runtime(hub, store)
        runtime.start_recording()
        app = build_app(runtime, auth)
        client = TestClient(app)
        headers = {"Authorization": "Bearer secret"}

        # Spy on the batched and single-context lookup methods
        orig_for_contexts = store.device_events_for_contexts
        orig_for_context = store.device_event_for_context
        calls_for_contexts = {"contexts": None}
        calls_for_context = []

        def spy_for_contexts(context_ids):
            calls_for_contexts["contexts"] = set(context_ids) if context_ids else set()
            return orig_for_contexts(context_ids)

        def spy_for_context(context_id):
            calls_for_context.append(context_id)
            return orig_for_context(context_id)

        monkeypatch.setattr(store, "device_events_for_contexts", spy_for_contexts)
        monkeypatch.setattr(store, "device_event_for_context", spy_for_context)

        try:
            # Create history rows for three entities
            now = datetime.now(UTC)
            for eid, state in [("light.a", "on"), ("light.b", "off"), ("light.c", "on")]:
                store._db.execute(
                    "INSERT INTO history(entity_id, state, attributes, last_changed, last_updated, state_changed, context_id) "
                    "VALUES (?, ?, '', ?, ?, 1, ?)",
                    (eid, state, now.timestamp(), now.timestamp(), f"ctx-{eid}"))
                store._db.execute(
                    "INSERT INTO device_events(time, domain, service, entity_ids, data_summary, context_id, "
                    "origin, user, source_device, client, kind, automation_id, automation_name, trigger, "
                    "caller_address, token) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (now.isoformat(), "light", "turn_on", eid, None, f"ctx-{eid}",
                     "user", "tester", None, "web", "unknown", None, None, None, None, None))
            store._db.commit()

            # Call logbook with multi-entity filter
            r = client.get("/api/logbook?entity_ids=light.a,light.b", headers=headers)
            assert r.status_code == 200, r.text
            entries = r.json()
            entity_ids = {e["entity_id"] for e in entries}
            assert entity_ids == {"light.a", "light.b"}, f"Got {entity_ids}"

            # Verify attribution fields present
            for e in entries:
                assert "context_user_id" in e
                assert "context_origin" in e
                assert "context_domain" in e
                assert "context_service" in e

            # Verify batched lookup was called exactly once with the expected contexts
            assert calls_for_contexts["contexts"] == {"ctx-light.a", "ctx-light.b"}
            # Verify single-context lookup was never called
            assert calls_for_context == []

        finally:
            await runtime.shutdown()
            store.close()


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
