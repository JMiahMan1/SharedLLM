"""The hourly purge of old history must not hold up the hub: for up to 12 seconds an hour no light or lock answered."""
from __future__ import annotations

import json
import threading
import time
from datetime import UTC, datetime, timedelta

import pytest

from services.homehub import store as store_mod
from services.homehub.store import Store


@pytest.fixture
def store(tmp_path):
    s = Store(str(tmp_path / "hub.db"))
    yield s
    s.close()


def add(store: Store, eid: str, days_old: float, count: int = 1, attrs: str = "a") -> None:
    when = (datetime.now(UTC) - timedelta(days=days_old)).timestamp()
    store._exec("BEGIN")
    store.write_history(store._db, [
        (eid, str(i), json.dumps({"v": f"{attrs}{i}"}), f"{attrs}{i}", when, when + i / 1000, 1, None) for i in range(count)])
    store._exec("COMMIT")


def count(store: Store, table: str, where: str = "1") -> int:
    return store._fetchone(f"SELECT COUNT(*) FROM {table} WHERE {where}")[0]


def test_other_writers_get_in_while_a_large_purge_runs(store):
    add(store, "sensor.old", 40, 20000)
    in_transaction = store.connect()
    done = threading.Event()
    purge = threading.Thread(target=lambda: (store.prune_history(30, in_transaction), done.set()))
    purge.start()
    waits = []
    while not done.is_set():
        began = time.monotonic()
        store.set_kv("beat", began)  # what the event loop does all the time
        waits.append(time.monotonic() - began)
        time.sleep(0.005)
    purge.join()
    in_transaction.close()
    assert count(store, "history") == 0 and count(store, "state_attributes") == 0
    assert len(waits) > 20, "the writes only got in once the purge was over"
    assert max(waits) < 1.0


def test_a_purge_never_reads_every_attribute_row(store):
    """The pass over all attributes was the long part; only those of the deleted rows are looked up."""
    add(store, "sensor.new", 1, 300, "keep")
    add(store, "sensor.old", 40, 3, "drop")
    seen: list[str] = []
    store._db.set_trace_callback(seen.append)
    assert store.prune_history(30) == 3
    store._db.set_trace_callback(None)
    assert not [q for q in seen if "state_attributes" in q and "NOT IN" in q]
    assert count(store, "state_attributes") == 300


def test_attributes_still_named_by_a_newer_row_stay(store):
    add(store, "sensor.old", 40, 1, "shared")
    add(store, "sensor.new", 1, 1, "shared")
    assert store.prune_history(30) == 1
    assert store.history(["sensor.new"], datetime(2020, 1, 1, tzinfo=UTC))[0]["attributes"] == {"v": "shared0"}
    # The same attributes again after their row is gone: a fresh row, never a stale cached id.
    store.prune_history(0)
    assert count(store, "state_attributes") == 0
    add(store, "sensor.new", 1, 1, "shared")
    assert store.history(["sensor.new"], datetime(2020, 1, 1, tzinfo=UTC))[0]["attributes"] == {"v": "shared0"}


def test_locks_and_doors_keep_their_own_longer_time(store):
    for days in (10, 40, 400):
        add(store, "lock.front", days)
        add(store, "sensor.temp", days)
    store.prune_history(30, keep_entities={"lock.front"}, keep_entities_days=365)
    assert count(store, "history", "entity_id='sensor.temp'") == 1
    assert count(store, "history", "entity_id='lock.front'") == 2, "40 days old is within the lock's 365"
    store.prune_history(30, keep_entities={"lock.front"}, keep_entities_days=None)
    assert count(store, "history", "entity_id='lock.front'") == 2


def test_more_rows_than_one_round(store, monkeypatch):
    monkeypatch.setattr(store_mod, "PURGE_ROUND", 100)
    monkeypatch.setattr(store_mod, "PURGE_BATCH", 30)
    monkeypatch.setattr(store_mod, "PURGE_PAUSE_S", 0)
    add(store, "sensor.old", 40, 450)
    add(store, "lock.front", 40, 150, "lock")
    assert store.prune_history(30, keep_entities={"lock.front"}) == 450
    assert store.purge_entities(lambda eid: eid == "lock.front") == 150
    assert count(store, "history") == 0
