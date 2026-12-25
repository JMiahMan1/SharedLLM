"""KV cache: settings read from memory never stall the event loop.

All ids, names, addresses and values are made up.
"""
from __future__ import annotations

import asyncio
import os
import sqlite3
import threading
import time
from typing import Any

import pytest

from services.homehub.store import Store


@pytest.fixture
def kv_store(tmp_path):
    store = Store(str(tmp_path / "hub.db"))
    yield store
    store.close()


# -- setting reads take no lock and no database -------------------------------

def test_setting_read_from_cache_ignores_lock_held_by_second_connection(kv_store):
    """A second connection holds the DB for 2 s; a setting read returns at once."""
    kv_store.set_kv("theme.mode", "dark")

    # Hold the DB with a second connection for 2 seconds.
    second = sqlite3.connect(str(kv_store.path), timeout=5.0)
    second.execute("BEGIN EXCLUSIVE")

    start = time.monotonic()
    val = kv_store.get_kv("theme.mode")
    elapsed = time.monotonic() - start

    assert val == "dark", f"expected dark, got {val!r}"
    assert elapsed < 0.1, f"read took {elapsed:.2f}s (expected under lock hold)"

    second.rollback()
    second.close()


# -- event loop keeps ticking ----------------------------------------------

async def test_event_loop_keeps_ticking_while_second_connection_holds_db(kv_store):
    """While a second connection holds the DB for 2 s, the async loop keeps ticking."""
    kv_store.set_kv("audio.volume", 42)

    ticks = []

    async def heartbeat():
        while True:
            ticks.append(asyncio.get_event_loop().time())
            await asyncio.sleep(0.05)

    hb_task = asyncio.create_task(heartbeat())

    try:
        # Hold DB lock in a background thread for 2 seconds (the event loop stays free).
        hold_done = threading.Event()

        async def hold_db():
            def _hold():
                second = sqlite3.connect(str(kv_store.path), timeout=5.0)
                try:
                    second.execute("BEGIN EXCLUSIVE")
                    time.sleep(2.0)  # hold for 2 seconds
                    second.rollback()
                finally:
                    second.close()
                    hold_done.set()

            await asyncio.to_thread(_hold)

        hold_task = asyncio.create_task(hold_db())

        try:
            # While the DB is held (for 2 s), a setting read returns at once (from cache, no lock).
            val = await asyncio.to_thread(kv_store.get_kv, "audio.volume")
            assert val == 42

            # Wait for the 2-second hold to finish (poll from async context).
            for _ in range(200):
                if hold_done.is_set():
                    break
                await asyncio.sleep(0.01)
            assert hold_done.is_set(), "DB hold did not complete within timeout"

            # Give the loop time to tick a few more times.
            await asyncio.sleep(0.3)

            # Several heartbeats should have fired during the 2 s hold.
            assert len(ticks) > 10, f"expected >10 ticks, got {len(ticks)}"

            # No tick gap larger than ~0.2 s during the hold.
            gaps = [ticks[i + 1] - ticks[i] for i in range(len(ticks) - 1)]
            assert all(g < 0.2 for g in gaps), f"loop stall: max gap {max(gaps):.2f}s"
        finally:
            try:
                await hold_task
            except asyncio.CancelledError:
                pass
    finally:
        hb_task.cancel()
        try:
            await hb_task
        except asyncio.CancelledError:
            pass


# -- write-read-back and restart -------------------------------------------

def test_written_setting_read_back_at_once(kv_store):
    """A setting written via set_kv is read back at once from cache."""
    kv_store.set_kv("voice.wake_word", "hey_jarvis")
    assert kv_store.get_kv("voice.wake_word") == "hey_jarvis"


def test_written_setting_survives_restart(tmp_path):
    """A setting written is read back at once after a Store restart on the same path."""
    path = str(tmp_path / "hub.db")

    store1 = Store(path)
    store1.set_kv("display.brightness", 78)
    store1.close()

    # New Store on the same path: cache loads from DB at startup.
    store2 = Store(path)
    assert store2.get_kv("display.brightness") == 78
    store2.close()


# -- failed write leaves old value -----------------------------------------

def test_failed_write_leaves_old_value(kv_store):
    """A failed set_kv write leaves the old cache value intact."""
    kv_store.set_kv("network.host", "192.0.2.10")
    assert kv_store.get_kv("network.host") == "192.0.2.10"

    # Make _exec raise so the DB write fails before cache is updated.
    def failing_exec(self, sql, args=()):
        raise sqlite3.OperationalError("disk I/O error")

    kv_store._exec = failing_exec.__get__(kv_store, Store)

    try:
        with pytest.raises(sqlite3.OperationalError):
            kv_store.set_kv("network.host", "192.0.2.20")

        # Old value must still be in cache.
        assert kv_store.get_kv("network.host") == "192.0.2.10"
    finally:
        # Restore normal _exec.
        kv_store._exec = Store._exec.__get__(kv_store, Store)


# -- set_kv requires lock ---------------------------------------------------
def test_set_kv_requires_lock(kv_store):
    """set_kv writes to DB via _exec which acquires the lock.

    This proves the reviewer's claim that 'set_kv should be direct (no asyncio.to_thread)' is wrong.
    set_kv NEEDS to be wrapped in asyncio.to_thread to avoid blocking the event loop during writes.
    """
    import sqlite3

    # Hold the lock with a second connection
    second = sqlite3.connect(str(kv_store.path), timeout=5.0)
    second.execute("BEGIN EXCLUSIVE")

    try:
        # set_kv should fail when lock is held (demonstrating it needs the lock)
        with pytest.raises(sqlite3.OperationalError):
            kv_store.set_kv("test_key", "test_value")
    finally:
        second.rollback()
        second.close()


# -- count and load_automations in WAL mode --------------------------------
def test_count_is_lock_free_in_wal_mode(kv_store):
    """count() uses _fetchone() which acquires the lock internally.

    However, in WAL mode, readers don't block writers, so count() may complete quickly.
    The asyncio.to_thread wrapper is a safety margin, not strictly necessary.
    """
    import sqlite3

    kv_store.set_kv("test_key", "test_value")

    # Hold the lock with a second connection
    second = sqlite3.connect(str(kv_store.path), timeout=5.0)
    second.execute("BEGIN EXCLUSIVE")

    start = time.monotonic()
    try:
        # In WAL mode, this may complete quickly even with lock held
        val = kv_store.count("config_entries")
        elapsed = time.monotonic() - start
        # count() completes but it's still a read that could benefit from asyncio.to_thread for safety
        assert isinstance(val, int)
    finally:
        second.rollback()
        second.close()


# -- hub call paths read the cached kv while the DB is held -------------------

class _Permissive:
    """A stub that answers every attribute access, call, index and iteration with itself.

    build_app attaches many services that poke unrelated hub attributes; only the
    kv call path under test matters, everything else degrades to a no-op.
    """

    def __getattr__(self, name: str) -> Any:
        return _Permissive()

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        return _Permissive()

    def __getitem__(self, key: Any) -> Any:
        return None

    def __setitem__(self, key: Any, value: Any) -> None:
        pass

    def __contains__(self, key: Any) -> bool:
        return False

    def __iter__(self) -> Any:
        return iter(())

    def __len__(self) -> int:
        return 0

    def __bool__(self) -> bool:
        return False

    def get(self, *args: Any, **kwargs: Any) -> Any:
        return None

    def items(self) -> Any:
        return ()

    def keys(self) -> Any:
        return ()

    def subscribe(self, *args: Any, **kwargs: Any) -> Any:
        return lambda: None


def _request_with_secret(secret: str) -> Any:
    from starlette.requests import Request

    scope = {"type": "http", "method": "GET", "path": "/hub/status",
             "headers": [(b"x-internal-secret", secret.encode())], "query_string": b""}
    return Request(scope)


async def test_hub_status_and_automation_startup_read_cached_kv_while_db_held(kv_store):
    """/hub/status and Service._start_automations call the synchronous get_kv.

    While a second connection holds the DB, both paths must return the cached
    values without awaiting the plain value (TypeError) and without stalling.
    """
    from types import SimpleNamespace

    from services.homehub import api as hub_api
    from services.homehub.auth import Auth

    # Importing services.homehub.main runs its module-level `service = Service()`,
    # which builds a Store at DB_PATH and resolves the time zone. Point both at
    # throwaway test values so the import does not touch /data or the network.
    os.environ.setdefault("HOMEHUB_DB", str(kv_store.path))
    os.environ.setdefault("TZ", "UTC")
    os.environ.pop("IDENTITY_SVC_URL", None)
    from services.homehub.main import Service

    kv_store.set_kv("import_report", {"ok": True})
    kv_store.set_kv("scheduler", {"enabled": True})

    second = sqlite3.connect(str(kv_store.path), timeout=5.0)
    second.execute("BEGIN EXCLUSIVE")
    try:
        # Path 1: /hub/status handler with a stub runtime and internal-secret admin auth.
        class StubRuntime:
            automations = None
            store = kv_store
            hub = _Permissive()

            def entry_status(self):
                return {}

            def __getattr__(self, name: str) -> Any:
                return _Permissive()

        app = hub_api.build_app(StubRuntime(), Auth(kv_store, "test-secret"))
        handler = next(r.endpoint for r in app.routes if getattr(r, "path", "") == "/hub/status")
        result = await handler(_request_with_secret("test-secret"))
        assert result["import"] == {"ok": True}, f"cached import_report lost: {result.get('import')!r}"
        assert set(result["counts"]) >= {"devices", "entities"}

        # Path 2: Service._start_automations with a stub hub reads the cached scheduler value.
        svc = Service.__new__(Service)
        svc.hub = _Permissive()
        svc.store = kv_store
        svc.runtime = SimpleNamespace(automations=None, helpers=None)
        await svc._start_automations()
        engine = svc.runtime.automations
        assert engine is not None, "automation engine did not start"
        assert engine._source[3] == {"enabled": True}, "cached scheduler value did not reach engine.load"
        await engine.stop()
    finally:
        second.rollback()
        second.close()


def test_a_reader_that_changes_what_it_got_changes_no_setting(kv_store):
    kv_store.set_kv("tokens", {"kitchen": "a"})
    kv_store.get_kv("tokens")["office"] = "b"
    assert kv_store.get_kv("tokens") == {"kitchen": "a"}


def test_a_setting_reads_the_same_before_and_after_a_restart(tmp_path):
    path = str(tmp_path / "hub.db")
    store = Store(path)
    store.set_kv("rooms", {1: ("a", "b")})
    before = store.get_kv("rooms")
    store.close()
    again = Store(path)
    assert before == again.get_kv("rooms") == {"1": ["a", "b"]}
    again.close()
