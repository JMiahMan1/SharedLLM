"""The recorder: what goes into history, and the thread that writes it.

HA's recorder, and a little more:

* **Unrecorded attributes.** Each domain names attributes that churn without meaning anything later (a camera's
  rotating ``access_token``, the sun's ``azimuth``, a player's ``media_position``); history leaves them out, as
  HA's ``_unrecorded_attributes`` do. A driver adds its own (``Driver.unrecorded_attributes``). The live state and
  the state restored at startup keep every attribute: only history rows are trimmed.
* **No row for nothing.** A change that touched only unrecorded attributes (the state and every recorded
  attribute as they were last written) writes no history row.
* **Shared attributes.** Equal attribute sets are stored once in ``state_attributes`` (store.py) and history rows
  point at them. Older rows keep their own column and read the same.
* **Exclusions.** Entity ids, globs and domains an admin leaves out (``GET``/``PUT /hub/recorder``), the hub
  setting ``recorder_settings``; no household names live in code. Retention (``keep_days``) is a setting too.
* **Purges.** ``recorder.purge`` (``keep_days``, ``repack``, ``apply_filter``) and ``recorder.purge_entities``,
  admin only over the API, as in HA.
* **Off the event loop.** Rows go to a writer thread on its own SQLite connection through a bounded queue and are
  committed in batches (``COMMIT_INTERVAL_S``); a history read first waits for what is queued, and shutdown
  flushes.

| Route | Who | What |
|---|---|---|
| ``GET /hub/recorder`` | admins | The settings, the per-domain unrecorded attributes, the writer's counters |
| ``PUT /hub/recorder`` | admins | Change ``keep_days`` and ``exclude`` (``domains``, ``entity_globs``, ``entities``) |
| ``GET /hub/recorder/size`` | admins | Database size, row counts, rows per day, the busiest entities of the last 24 h |
"""
from __future__ import annotations

import asyncio
import concurrent.futures
import contextlib
import json
import logging
import os
import queue
import re
import sqlite3
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any, ClassVar

from fastapi import APIRouter, HTTPException, Request

from services.homehub.core import HubError, ServiceCall, State
from services.homehub.store import Store, attrs_hash, canonical_attrs, entity_matcher

log = logging.getLogger("homehub.recorder")

DOMAIN = "recorder"
SETTINGS_KEY = "recorder_settings"
DEFAULT_KEEP_DAYS = 30
MAX_KEEP_DAYS = 3650
#: How long rows wait in the writer before they are committed together.
COMMIT_INTERVAL_S = 1.0
#: Rows committed in one transaction at most (a burst commits early).
MAX_BATCH = 1000
#: Queue length before new rows are dropped (and counted): about a quarter hour of a busy hub's changes.
MAX_QUEUE = 50000
#: How long a reader waits for the writer to commit what it holds before reading anyway.
SYNC_TIMEOUT_S = 5.0
DROP_REPORT_EVERY_S = 60.0

#: HA's ``ALL_DOMAIN_EXCLUDE_ATTRS``: never recorded for any entity.
ALL_DOMAINS_UNRECORDED = frozenset({"attribution", "restored", "supported_features"})

#: HA's per-platform ``_entity_component_unrecorded_attributes`` / ``_unrecorded_attributes`` for the domains a
#: hub has. Conservative: only attributes HA itself leaves out, which are lists of choices, limits and churn.
UNRECORDED_ATTRIBUTES: dict[str, frozenset[str]] = {
    "automation": frozenset({"current", "last_triggered", "max", "mode"}),
    "camera": frozenset({"access_token", "entity_picture"}),
    "climate": frozenset({"fan_modes", "hvac_modes", "max_humidity", "max_temp", "min_humidity", "min_temp",
                          "preset_modes", "swing_horizontal_modes", "swing_modes", "target_temp_step"}),
    "event": frozenset({"event_types"}),
    "fan": frozenset({"preset_modes"}),
    "humidifier": frozenset({"available_modes", "max_humidity", "min_humidity"}),
    "image": frozenset({"access_token", "entity_picture"}),
    "input_boolean": frozenset({"editable"}),
    "input_button": frozenset({"editable"}),
    "input_datetime": frozenset({"editable"}),
    "input_number": frozenset({"editable", "initial", "max", "min", "step"}),
    "input_select": frozenset({"editable"}),
    "input_text": frozenset({"editable", "max", "min", "mode", "pattern"}),
    "light": frozenset({"effect_list", "max_color_temp_kelvin", "max_mireds", "min_color_temp_kelvin", "min_mireds",
                        "supported_color_modes"}),
    "media_player": frozenset({"entity_picture", "entity_picture_local", "media_position",
                               "media_position_updated_at", "sound_mode_list", "source_list"}),
    "number": frozenset({"max", "min", "mode", "step"}),
    "remote": frozenset({"activity_list"}),
    "schedule": frozenset({"editable", "next_event"}),
    "script": frozenset({"current", "last_action", "last_triggered", "max", "mode"}),
    "select": frozenset({"options"}),
    "siren": frozenset({"available_tones"}),
    "sun": frozenset({"azimuth", "elevation", "next_dawn", "next_dusk", "next_midnight", "next_noon", "next_rising",
                      "next_setting", "rising"}),
    "text": frozenset({"max", "min", "mode", "pattern"}),
    "update": frozenset({"entity_picture", "in_progress", "release_summary", "update_percentage"}),
    "vacuum": frozenset({"fan_speed_list"}),
    "water_heater": frozenset({"max_temp", "min_temp", "operation_list"}),
}

_DOMAIN_RE = re.compile(r"^[a-z0-9_]+$")
_ENTITY_RE = re.compile(r"^[a-z0-9_]+\.[a-z0-9_]+$")
_GLOB_RE = re.compile(r"^[a-z0-9_.*?\[\]!-]+$")


#: Device history these entities must keep at least as long as the journal (covers, locks,
#: door/window/contact/garage/alarm). ``keep_days`` is null: never purged automatically.
DEFAULT_PROTECTED = {
    "keep_days": None,
    "domains": ["cover", "lock", "alarm_control_panel"],
    "entity_globs": ["binary_sensor.*door*", "binary_sensor.*window*", "binary_sensor.*contact*",
                     "binary_sensor.*garage*", "binary_sensor.*lock*"],
    "entities": [],
}


def default_settings() -> dict[str, Any]:
    return {"keep_days": DEFAULT_KEEP_DAYS,
            "exclude": {"domains": [], "entity_globs": [], "entities": []},
            "protected": json.loads(json.dumps(DEFAULT_PROTECTED))}


def _validate_filter(ex: Any, name: str) -> dict[str, Any]:
    if not isinstance(ex, dict):
        raise ValueError(f"{name} must be an object with domains, entity_globs and entities")
    unknown = set(ex) - {"domains", "entity_globs", "entities"}
    if unknown:
        raise ValueError(f"Unknown {name} key: {sorted(unknown)[0]}")
    checks = {"domains": (_DOMAIN_RE, "a domain such as sensor"),
              "entity_globs": (_GLOB_RE, "a glob such as sensor.*_signal"),
              "entities": (_ENTITY_RE, "an entity id such as sensor.example")}
    out: dict[str, Any] = {}
    for key, (pattern, what) in checks.items():
        if key not in ex:
            continue
        items = ex[key]
        if not isinstance(items, list) or not all(isinstance(i, str) for i in items):
            raise ValueError(f"{name}.{key} must be a list of strings")
        cleaned = list(dict.fromkeys(i.strip().lower() for i in items if i.strip()))
        bad = [i for i in cleaned if not pattern.match(i)]
        if bad:
            raise ValueError(f"{name}.{key}: {bad[0]!r} is not {what}")
        out[key] = cleaned
    return out


def validate_settings(raw: Any, current: dict[str, Any] | None = None) -> dict[str, Any]:
    """A full settings document from a (partial) change; raises ValueError naming what is wrong."""
    if not isinstance(raw, dict):
        raise ValueError("The settings must be a JSON object")
    unknown = set(raw) - {"keep_days", "exclude", "protected"}
    if unknown:
        raise ValueError(f"Unknown setting: {sorted(unknown)[0]}")
    out = json.loads(json.dumps(current or default_settings()))
    # Back-compat: older settings had no protected block.
    if "protected" not in out:
        out["protected"] = json.loads(json.dumps(DEFAULT_PROTECTED))
    if "keep_days" in raw:
        days = raw["keep_days"]
        if isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= MAX_KEEP_DAYS:
            raise ValueError(f"keep_days must be a whole number of days from 1 to {MAX_KEEP_DAYS}")
        out["keep_days"] = days
    if "exclude" in raw:
        out["exclude"] = {**out["exclude"], **_validate_filter(raw["exclude"], "exclude")}
    if "protected" in raw:
        prot = raw["protected"]
        if not isinstance(prot, dict):
            raise ValueError("protected must be an object")
        unknown = set(prot) - {"keep_days", "domains", "entity_globs", "entities"}
        if unknown:
            raise ValueError(f"Unknown protected key: {sorted(unknown)[0]}")
        merged = dict(out.get("protected") or DEFAULT_PROTECTED)
        if "keep_days" in prot:
            pk = prot["keep_days"]
            if pk is None:
                merged["keep_days"] = None
            elif isinstance(pk, bool) or not isinstance(pk, int) or not 1 <= pk <= MAX_KEEP_DAYS:
                raise ValueError(f"protected.keep_days must be null or a whole number of days from 1 to {MAX_KEEP_DAYS}")
            else:
                merged["keep_days"] = pk
        merged.update(_validate_filter(prot, "protected"))
        out["protected"] = merged
    return out


class HistoryWriter:
    """One thread, one SQLite connection: history rows and restore states, committed in batches.

    ``submit`` never blocks (the event loop calls it); a full queue drops the row and counts it. ``sync`` waits
    for everything queued before it to be committed. ``run_job`` runs a function on the writer's connection
    between batches (purges), so nothing else writes history while it runs.
    """

    def __init__(self, store: Store, *, commit_interval: float = COMMIT_INTERVAL_S, max_queue: int = MAX_QUEUE,
                 max_batch: int = MAX_BATCH) -> None:
        self.store = store
        self.commit_interval = commit_interval
        self.max_batch = max_batch
        self.q: queue.Queue = queue.Queue(maxsize=max_queue)
        self.written = 0
        self.dropped = 0
        self.failed = 0
        self.batches = 0
        #: Entities whose rows were in a batch that could not be committed. The recorder drains it
        #: (``take_uncommitted``) so it does not skip the next identical state as already recorded.
        self._uncommitted: set[str] = set()
        self._uncommitted_lock = threading.Lock()
        self._last_drop_report = 0.0
        self._thread = threading.Thread(target=self._run, name="homehub-recorder", daemon=True)
        self._started = False

    def start(self) -> None:
        self._started = True
        self._thread.start()

    @property
    def alive(self) -> bool:
        return self._thread.is_alive()

    def submit(self, kind: str, payload: Any) -> bool:
        try:
            self.q.put_nowait((kind, payload))
            return True
        except queue.Full:
            self.dropped += 1
            now = time.monotonic()
            if now - self._last_drop_report >= DROP_REPORT_EVERY_S:
                self._last_drop_report = now
                log.warning("recorder queue is full (%d waiting): %d rows dropped so far", self.q.qsize(), self.dropped)
            return False

    def take_uncommitted(self) -> set[str]:
        """The entities whose rows were lost to a failed commit since the last call."""
        if not self._uncommitted:
            return set()
        with self._uncommitted_lock:
            out, self._uncommitted = self._uncommitted, set()
        return out

    def sync(self, timeout: float = SYNC_TIMEOUT_S) -> bool:
        """Wait until what was queued before this call is committed. False if the writer did not answer."""
        if threading.current_thread() is self._thread or not self.alive:
            return False
        done = threading.Event()
        try:
            self.q.put(("sync", done), timeout=timeout)
        except queue.Full:
            return False
        return done.wait(timeout)

    def run_job(self, fn: Callable[[sqlite3.Connection], Any]) -> concurrent.futures.Future:
        fut: concurrent.futures.Future = concurrent.futures.Future()
        if not self.alive:
            fut.set_exception(RuntimeError("the recorder is not running"))
            return fut
        self.q.put(("job", (fn, fut)))
        return fut

    def stop(self, timeout: float = 30.0) -> None:
        """Commit what is queued and end the thread."""
        if not self._started or not self.alive:
            return
        try:
            self.q.put(("stop", None), timeout=timeout)
        except queue.Full:
            log.warning("recorder queue stayed full at shutdown; %d rows are lost", self.q.qsize())
            return
        self._thread.join(timeout)
        if self._thread.is_alive():
            log.warning("recorder writer did not finish within %.0f s of shutdown", timeout)

    def _run(self) -> None:
        db = self.store.connect()
        rows: list[tuple] = []
        lasts: dict[str, str] = {}
        due: float | None = None

        def flush() -> None:
            nonlocal rows, lasts, due
            if not rows and not lasts:
                due = None
                return
            batch, latest = rows, lasts
            rows, lasts, due = [], {}, None
            try:
                db.execute("BEGIN")
                if batch:
                    self.store.write_history(db, batch)
                if latest:
                    db.executemany("INSERT OR REPLACE INTO last_states(entity_id, doc) VALUES (?, ?)",
                                   list(latest.items()))
                db.execute("COMMIT")
                self.written += len(batch)
                self.batches += 1
            except Exception:
                self.failed += len(batch)
                with self._uncommitted_lock:
                    self._uncommitted.update(row[0] for row in batch)
                log.exception("recorder could not commit %d rows", len(batch))
                with contextlib.suppress(sqlite3.Error):
                    db.execute("ROLLBACK")
                # A rolled-back insert may have handed out attribute ids that do not exist.
                self.store.forget_attribute_ids()

        try:
            while True:
                timeout = None if due is None else max(0.0, due - time.monotonic())
                try:
                    kind, payload = self.q.get(timeout=timeout)
                except queue.Empty:
                    flush()
                    continue
                if kind == "row":
                    rows.append(payload)
                elif kind == "last":
                    lasts[payload[0]] = payload[1]
                elif kind == "sync":
                    flush()
                    payload.set()
                    continue
                elif kind == "job":
                    flush()
                    fn, fut = payload
                    if fut.set_running_or_notify_cancel():
                        try:
                            fut.set_result(fn(db))
                        except BaseException as exc:  # handed to the caller
                            fut.set_exception(exc)
                    continue
                elif kind == "stop":
                    flush()
                    return
                if due is None:
                    due = time.monotonic() + self.commit_interval
                if len(rows) >= self.max_batch:
                    flush()
        except Exception:
            log.exception("recorder writer stopped")
        finally:
            db.close()


#: ``Recorder._last`` for an entity whose latest row was dropped or rolled back: it compares unequal to every
#: real state, and (unlike a missing entry) stops the old-state shortcut assuming the old state was recorded.
NOT_RECORDED = ("\x00not recorded", "")


class Recorder:
    """Decides what history keeps and hands it to the writer (or writes it at once without a thread)."""

    def __init__(self, hub: Any, store: Store, *, threaded: bool | None = None,
                 commit_interval: float = COMMIT_INTERVAL_S, max_queue: int = MAX_QUEUE) -> None:
        self.hub = hub
        self.store = store
        if threaded is None:
            threaded = store.path != ":memory:"  # a second connection to :memory: is another database
        self.writer = HistoryWriter(store, commit_interval=commit_interval, max_queue=max_queue) if threaded else None
        self.settings = default_settings()
        self._excluded: Callable[[str], bool] = lambda _eid: False
        #: entity -> (state, attribute hash) last written, so a change of unrecorded attributes alone is skipped.
        self._last: dict[str, tuple[str, str]] = {}
        self.recorded = 0
        self.skipped = 0
        self.excluded = 0
        self._unsub: Callable[[], None] | None = None
        #: One worker: ``state_changed`` events are recorded in exact order and the recorder's
        #: SQLite connection is never touched by two threads at once. Threads are only spawned
        #: on the first submit, so a recorder that never goes off the loop costs nothing.
        self._executor: concurrent.futures.ThreadPoolExecutor = concurrent.futures.ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="homehub-recorder")
        self._pending: set[concurrent.futures.Future] = set()
        self._pending_lock = threading.Lock()
        self.load_settings()

    # -- settings -------------------------------------------------------------
    def load_settings(self) -> None:
        raw = self.store.get_kv(SETTINGS_KEY)
        try:
            self.apply_settings(validate_settings(raw) if raw else default_settings())
        except ValueError as exc:
            log.warning("recorder settings are not usable (%s); using the defaults", exc)
            self.apply_settings(default_settings())

    def apply_settings(self, settings: dict[str, Any]) -> None:
        self.settings = settings
        ex = settings["exclude"]
        self._excluded = entity_matcher(ex["entities"], ex["domains"], ex["entity_globs"])
        prot = settings.get("protected") or DEFAULT_PROTECTED
        self._protected_match = entity_matcher(prot.get("entities") or [], prot.get("domains") or [],
                                               prot.get("entity_globs") or [])
        self._protected_keep_days = prot.get("keep_days", None)

    def save_settings(self, settings: dict[str, Any]) -> None:
        self.store.set_kv(SETTINGS_KEY, settings)
        self.apply_settings(settings)

    @property
    def keep_days(self) -> int:
        return int(self.settings["keep_days"])

    @property
    def protected_keep_days(self) -> int | None:
        v = getattr(self, "_protected_keep_days", None)
        return None if v is None else int(v)

    def protected_entity_ids(self) -> set[str]:
        match = getattr(self, "_protected_match", None)
        if match is None:
            return set()
        ids: set[str] = set()
        hub = getattr(self, "hub", None)
        if hub is not None:
            for eid, ent in getattr(hub, "entities", {}).items():
                if match(eid):
                    ids.add(eid)
                    continue
                # Door/window/contact/garage/lock sensors and alarm panels: keep their history as
                # long as the journal, even if the name does not match a glob.
                st = hub.states.get(eid)
                dc = str((getattr(ent, "capabilities", None) or {}).get("device_class")
                         or ((st.attributes or {}).get("device_class") if st is not None else None)
                         or "")
                if eid.startswith("binary_sensor.") and dc in {
                    "door", "window", "garage_door", "opening", "lock", "contact", "tamper", "safety",
                }:
                    ids.add(eid)
                if eid.startswith("alarm_control_panel."):
                    ids.add(eid)
        return ids

    def is_excluded(self, entity_id: str) -> bool:
        return self._excluded(entity_id)

    # -- what a row holds -------------------------------------------------------
    def unrecorded_for(self, entity_id: str) -> frozenset[str]:
        domain = entity_id.split(".", 1)[0]
        out = ALL_DOMAINS_UNRECORDED | UNRECORDED_ATTRIBUTES.get(domain, frozenset())
        ent = self.hub.entities.get(entity_id)
        driver = self.hub.drivers.get(ent.config_entry_id) if ent is not None and ent.config_entry_id else None
        extra = getattr(driver, "unrecorded_attributes", None) if driver is not None else None
        return out | frozenset(extra) if extra else out

    def recorded_attributes(self, state: State) -> dict[str, Any]:
        drop = self.unrecorded_for(state.entity_id)
        return {k: v for k, v in state.attributes.items() if k not in drop}

    # -- recording --------------------------------------------------------------
    def start(self) -> None:
        if self.writer is not None:
            self.writer.start()
            self.store.writer = self.writer
        self._unsub = self.hub.bus.subscribe(self._on_change, "state_changed")

    def detach(self) -> None:
        """Stop listening for changes (on the event loop)."""
        if self._unsub is not None:
            self._unsub()
            self._unsub = None

    def stop(self) -> None:
        """Stop listening, drain in-flight recordings into the writer, then commit and stop the writer.

        The drain runs before ``writer.stop`` so a change still being recorded when shutdown
        begins is committed instead of lost.
        """
        self.detach()
        if self.writer is not None:
            self.drain()
            self.writer.stop()
            if self.store.writer is self.writer:
                self.store.writer = None
        self.close()

    def drain(self, timeout: float | None = None) -> None:
        """Wait until every offloaded ``handle`` has submitted its row to the writer queue.

        ``stop`` calls this before the writer is stopped, so nothing recorded so far is lost.
        """
        with self._pending_lock:
            pending = list(self._pending)
        if pending:
            concurrent.futures.wait(pending, timeout=timeout)

    def close(self) -> None:
        """Shut down the executor after ``drain``; no more changes can be recorded afterwards."""
        if self._executor is not None:
            self._executor.shutdown(wait=True)
            self._executor = None

    def _offload(self, fn: Callable[..., Any], *args: Any) -> concurrent.futures.Future | None:
        """Submit ``fn`` to the recorder's single worker and track it for ``drain``.

        Returns None (and logs) when the executor is already shut down.
        """
        if self._executor is None:
            return None
        try:
            fut = self._executor.submit(fn, *args)
        except RuntimeError:
            # Shut down between the None check and submit: nothing more can be recorded.
            log.warning("recorder executor is shut down; state change not recorded")
            return None
        with self._pending_lock:
            self._pending.add(fut)
            fut.add_done_callback(self._pending.discard)
        return fut

    def _on_change(self, _t: str, ev: dict[str, Any]) -> None:
        new, old = ev.get("new_state"), ev.get("old_state")
        if new is None:
            self._last.pop(ev.get("entity_id") or "", None)
            return
        try:
            try:
                asyncio.get_running_loop()
            except RuntimeError:
                # No event loop (e.g. a sync test driving states.set directly): record inline.
                self.handle(new, old)
                return
            eid = new.entity_id
            # Queue the restore state immediately (a non-blocking enqueue to the writer) so a
            # restart can always restore this state, even if shutdown races the recorder worker.
            # The rest stays on the event loop; only the slow synchronous SQLite physical-change
            # journal queries go to the single homehub-recorder worker.
            if self.writer is not None:
                self.writer.submit("last", (eid, json.dumps(new.as_dict(), default=str)))
            else:
                self.store.save_last_state(new)
            if self._excluded(eid):
                self.excluded += 1
                return
            if self.writer is not None:
                for lost in self.writer.take_uncommitted():
                    self._last[lost] = NOT_RECORDED  # its last row never reached the database
            canonical = canonical_attrs(self.recorded_attributes(new))
            digest = attrs_hash(canonical)
            prev = self._last.get(eid)
            if prev is None and old is not None and old.state == new.state:
                prev = (old.state, attrs_hash(canonical_attrs(self.recorded_attributes(old))))
            if prev == (new.state, digest):
                self.skipped += 1
                return
            # Only the synchronous SQLite physical-change journal runs on the executor: it never
            # stalls the event loop and is guarded against a closed database at teardown.
            self._offload(self._record_physical_change, new)
            row = (eid, new.state, canonical, digest, new.last_changed.timestamp(),
                   new.last_updated.timestamp(), int(old is None or old.state != new.state), new.context_id)
            if self.writer is not None:
                if not self.writer.submit("row", row):
                    # Dropped (the queue is full): it was never recorded, so the next identical
                    # state must be recorded when it comes again.
                    self._last[eid] = NOT_RECORDED
                    return
                # Queued: a commit that fails later hands the entity back through take_uncommitted.
                self._last[eid] = (new.state, digest)
            else:
                self._last[eid] = NOT_RECORDED  # until it is written: a failed write must not count as recorded
                with self.store._lock:
                    self.store.write_history(self.store._db, [row])
                self._last[eid] = (new.state, digest)
            self.recorded += 1
        except Exception:
            log.exception("recording %s failed", new.entity_id)

    def _record_change(self, new: State, old: State | None) -> None:
        """Run ``handle`` on the executor; log its failures instead of losing them.

        Guarded against ``sqlite3.ProgrammingError`` so a closed database at teardown never
        logs a traceback.
        """
        try:
            self.handle(new, old)
        except sqlite3.ProgrammingError:
            # The database was closed while this was queued: nothing more can be recorded.
            return
        except Exception:
            log.exception("recording %s failed", new.entity_id)

    #: How long after a command a state change still counts as caused by it (per domain).
    PHYSICAL_WINDOW_S: ClassVar[dict[str, float]] = {
        "cover": 10.0, "lock": 10.0, "garage_door": 10.0, "switch": 10.0, "light": 10.0,
        "fan": 10.0, "valve": 10.0, "siren": 10.0, "alarm_control_panel": 10.0,
    }
    PHYSICAL_WINDOW_DEFAULT_S: float = 10.0
    #: Domains that only measure. Nobody operates a reading, and the history already keeps every one:
    #: in the journal of who did what they were 9 of 10 rows (120,000 a day) and several queries each.
    MEASURING_DOMAINS: ClassVar[frozenset[str]] = frozenset({"sensor", "sun", "weather"})

    def _physical_window(self, entity_id: str) -> float:
        domain = entity_id.split(".", 1)[0]
        return self.PHYSICAL_WINDOW_S.get(domain, self.PHYSICAL_WINDOW_DEFAULT_S)

    def _record_physical_change(self, new: State) -> None:
        """A real state change with no recent command: changed at the device / outside Jarvis.

        Guarded against ``sqlite3.ProgrammingError`` so a closed database at teardown never
        logs a traceback.
        """
        eid = new.entity_id
        if new.state in (None, "", "unknown", "unavailable") or eid.split(".", 1)[0] in self.MEASURING_DOMAINS:
            return
        try:
            window = self._physical_window(eid)
            when = new.last_changed.isoformat() if hasattr(new.last_changed, "isoformat") else datetime.now(UTC).isoformat()
            if self.store.has_recent_command(eid, within_s=window, before=when):
                return
            event_id = self.store.append_device_event(
                time=when,
                domain=eid.split(".", 1)[0],
                service="state_changed",
                entity_ids=eid,
                data_summary=f"state={new.state}",
                context_id=new.context_id,
                origin="device",
                user="device",
                source_device=None,
                client="device",
                kind="device",
            )
            self.store.link_event_targets(event_id, [eid])
            self._link_physical_event(event_id, eid, when)
        except sqlite3.ProgrammingError:
            # The database was closed while this was queued: nothing more can be recorded.
            return
        except Exception:
            log.exception("physical-change journal failed for %s", eid)

    def _link_physical_event(self, event_id: int, entity_id: str, when: str) -> None:
        """Link a physical change to recent commands and nearby camera evidence."""
        try:
            cmds = self.store.recent_commands(entity_id, within_s=60.0, before=when)
            cmd_ids = [int(r["id"]) for r in cmds if r.get("origin") != "device"]
            if cmd_ids:
                self.store.link_events(event_id, cmd_ids, "related")
            hub = self.hub
            if hub is not None and hasattr(hub, "_link_camera_evidence"):
                hub._link_camera_evidence(event_id, [entity_id], when, 60.0)
        except Exception:
            log.exception("physical-event linking failed for %s", entity_id)

    def handle(self, new: State, old: State | None) -> None:
        eid = new.entity_id
        # The restore state keeps every attribute, excluded entity or not.
        if self.writer is not None:
            self.writer.submit("last", (eid, json.dumps(new.as_dict(), default=str)))
        else:
            self.store.save_last_state(new)
        if self._excluded(eid):
            self.excluded += 1
            return
        if self.writer is not None:
            for lost in self.writer.take_uncommitted():
                self._last[lost] = NOT_RECORDED  # its last row never reached the database
        canonical = canonical_attrs(self.recorded_attributes(new))
        digest = attrs_hash(canonical)
        prev = self._last.get(eid)
        if prev is None and old is not None and old.state == new.state:
            prev = (old.state, attrs_hash(canonical_attrs(self.recorded_attributes(old))))
        if prev == (new.state, digest):
            self.skipped += 1
            return
        self._record_physical_change(new)
        row = (eid, new.state, canonical, digest, new.last_changed.timestamp(), new.last_updated.timestamp(),
               int(old is None or old.state != new.state), new.context_id)
        if self.writer is not None:
            if not self.writer.submit("row", row):
                # Dropped (the queue is full): it was never recorded, so the next identical state must be.
                self._last[eid] = NOT_RECORDED
                return
            # Queued: a commit that fails later hands the entity back through take_uncommitted.
            self._last[eid] = (new.state, digest)
        else:
            self._last[eid] = NOT_RECORDED  # until it is written: a failed write must not count as recorded
            with self.store._lock:
                self.store.write_history(self.store._db, [row])
            self._last[eid] = (new.state, digest)
        self.recorded += 1

    # -- jobs on the writer's connection ------------------------------------------
    async def run_job(self, fn: Callable[[sqlite3.Connection | None], Any]) -> Any:
        if self.writer is not None and self.writer.alive:
            # Queueing may wait for room, so it happens off the loop too.
            return await asyncio.wrap_future(await asyncio.to_thread(self.writer.run_job, fn))
        return await asyncio.to_thread(fn, None)

    async def purge(self, keep_days: float | None = None, *, repack: bool = False, apply_filter: bool = False) -> int:
        days = self.keep_days if keep_days is None else keep_days
        excluded = self._excluded
        keep_entities = self.protected_entity_ids()
        keep_entities_days = self.protected_keep_days

        def job(db: sqlite3.Connection | None) -> int:
            n = self.store.prune_history(days, db, keep_entities=keep_entities,
                                         keep_entities_days=keep_entities_days)
            if apply_filter:
                # Never purge the entities whose history must outlive the journal.
                def filt(eid: str) -> bool:
                    return excluded(eid) and eid not in keep_entities
                n += self.store.purge_entities(filt, 0, db)
            if repack:
                self.store.repack(db)
            return n

        n = await self.run_job(job)
        if apply_filter:
            self._last.clear()
        log.info("recorder purge: %d rows older than %g days%s%s", n, days,
                 " and every excluded entity's" if apply_filter else "", ", repacked" if repack else "")
        return n

    async def purge_entities(self, match: Callable[[str], bool], keep_days: float = 0) -> int:
        n = await self.run_job(lambda db: self.store.purge_entities(match, keep_days, db))
        for eid in [e for e in self._last if match(e)]:
            self._last.pop(eid, None)
        return n

    def check_sensor_health(self) -> list[dict[str, Any]]:
        """Flag binary sensors that look stuck or only flip on reconnects. One admin notice each."""
        hub = self.hub
        store = self.store
        now = datetime.now(UTC)
        stuck_after = timedelta(days=3)
        relevant_dc = {"door", "window", "garage_door", "opening", "lock", "contact", "motion", "occupancy",
                       "tamper", "safety", "presence"}
        found: list[dict[str, Any]] = []
        for eid, ent in list(getattr(hub, "entities", {}).items()):
            if not eid.startswith("binary_sensor."):
                continue
            st = hub.states.get(eid)
            if st is None or st.state in ("unknown", "unavailable", "", None):
                continue
            attrs = st.attributes or {}
            dc = str(attrs.get("device_class") or "").lower()
            if dc not in relevant_dc:
                continue
            last_changed = st.last_changed
            if last_changed.tzinfo is None:
                last_changed = last_changed.replace(tzinfo=UTC)
            age = now - last_changed
            if age < stuck_after:
                # It changed recently: clear a previous stuck mark if it has recovered.
                prev = store.sensor_health(eid)
                if prev and prev.get("status") in {"stuck", "reconnect_only"}:
                    store.clear_sensor_health(eid)
                continue
            # Compare with its own history: a sensor that never changed may be normal, but one that
            # used to change and has been silent for days is suspect. The garage-door example is "stuck on".
            try:
                recent = store.history_rows((now - timedelta(days=30)).isoformat(), now.isoformat(),
                                            [eid], significant_only=True, limit=20)
            except Exception:
                recent = []
            prior_changes = len([r for r in recent if r.get("state") not in ("unknown", "unavailable")])
            if prior_changes < 2 and age < timedelta(days=7):
                continue
            reason = (f"{ent.name or eid} has reported {st.state} for {int(age.total_seconds() // 86400)} days "
                      f"with no change since {last_changed.date().isoformat()}.")
            prev = store.sensor_health(eid)
            notified_at = prev.get("notified_at") if prev else None
            store.set_sensor_health(eid, "stuck", last_changed.isoformat(), reason, notified_at=notified_at)
            health = store.sensor_health(eid) or {"entity_id": eid, "status": "stuck", "since": last_changed.isoformat(),
                                                  "reason": reason, "notified_at": notified_at}
            found.append(health)
            if not notified_at:
                self._notify_sensor_health(eid, ent.name or eid, reason)
                store.set_sensor_health(eid, "stuck", last_changed.isoformat(), reason, notified_at=now.isoformat())
        return found

    def _notify_sensor_health(self, entity_id: str, name: str, reason: str) -> None:
        """One admin notice per stuck sensor (persistent notification)."""
        hub = self.hub
        nid = "persistent_notification.sensor_health_" + re.sub(r"[^a-z0-9_]+", "_", entity_id.lower()).strip("_")
        try:
            hub.states.set(nid, "notifying", {
                "title": "Sensor may be stuck",
                "message": reason + " Check the sensor; automations that depend on it may not run.",
                "entity_id": entity_id,
                "friendly_name": f"Sensor health: {name}",
            })
        except Exception:
            log.exception("sensor health notification failed for %s", entity_id)

    def stats(self) -> dict[str, Any]:
        w = self.writer
        return {
            "threaded": w is not None, "running": bool(w and w.alive),
            "recorded": self.recorded, "skipped_unrecorded_only": self.skipped, "excluded": self.excluded,
            "queued": w.q.qsize() if w else 0, "written": w.written if w else self.recorded,
            "dropped": w.dropped if w else 0, "failed": w.failed if w else 0, "batches": w.batches if w else 0,
        }

    def health(self) -> dict[str, Any]:
        """Cheap enough for /health: the file size and the writer's backlog."""
        path = self.store.path
        size = os.path.getsize(path) if path != ":memory:" and os.path.exists(path) else 0
        s = self.stats()
        return {"db_bytes": size, "queued": s["queued"], "dropped": s["dropped"], "failed": s["failed"],
                "running": s["running"] or not s["threaded"], "keep_days": self.keep_days}


# -- services ---------------------------------------------------------------------------------------------------

def _days(value: Any, default: float, name: str = "keep_days") -> float:
    if value is None:
        return default
    try:
        days = float(value)
    except (TypeError, ValueError):
        raise HubError(f"{name} must be a number of days") from None
    if days < 0:
        raise HubError(f"{name} cannot be negative")
    return days


def _as_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [v.strip() for v in value.split(",") if v.strip()]
    return [str(v) for v in value]


def register_services(hub: Any, recorder: Recorder) -> None:
    async def purge(_hub: Any, call: ServiceCall) -> dict[str, Any]:
        days = _days(call.data.get("keep_days"), recorder.keep_days)
        n = await recorder.purge(days, repack=bool(call.data.get("repack")),
                                 apply_filter=bool(call.data.get("apply_filter")))
        return {"purged_rows": n}

    async def purge_entities(_hub: Any, call: ServiceCall) -> dict[str, Any]:
        ids, domains, globs = list(call.entity_ids), _as_list(call.data.get("domains")), \
            _as_list(call.data.get("entity_globs"))
        if not (ids or domains or globs):
            raise HubError("recorder.purge_entities needs an entity, a domain or a glob")
        n = await recorder.purge_entities(entity_matcher(ids, domains, globs),
                                          _days(call.data.get("keep_days"), 0))
        return {"purged_rows": n}

    hub.register_service(DOMAIN, "purge", purge, {"keep_days": {}, "repack": {}, "apply_filter": {}})
    hub.register_service(DOMAIN, "purge_entities", purge_entities,
                         {"entity_id": {}, "domains": {}, "entity_globs": {}, "keep_days": {}})
    hub.admin_services |= {(DOMAIN, "purge"), (DOMAIN, "purge_entities")}


# -- admin API ----------------------------------------------------------------------------------------------------

def build_router(runtime: Any, auth: Any) -> APIRouter:
    from services.homehub.auth import bearer

    router = APIRouter()

    def admin(request: Request) -> None:
        token = bearer(request.headers.get("authorization")) or request.headers.get("x-internal-secret")
        p = auth.authenticate(token)
        if p is None or not p.is_admin:
            raise HTTPException(401, detail="Unauthorized")

    def recorder() -> Recorder:
        rec = getattr(runtime, "recorder", None)
        if rec is None:
            raise HTTPException(503, detail="The recorder is not running")
        return rec

    def payload(rec: Recorder) -> dict[str, Any]:
        return {"settings": rec.settings, "defaults": default_settings(),
                "unrecorded_attributes": {"all": sorted(ALL_DOMAINS_UNRECORDED),
                                          **{d: sorted(a) for d, a in sorted(UNRECORDED_ATTRIBUTES.items())}},
                "stats": rec.stats()}

    @router.get("/hub/recorder")
    async def get_settings(request: Request) -> dict[str, Any]:
        admin(request)
        return payload(recorder())

    @router.put("/hub/recorder")
    async def put_settings(request: Request) -> dict[str, Any]:
        admin(request)
        rec = recorder()
        try:
            body = await request.json()
        except ValueError:
            body = None
        try:
            settings = validate_settings(body, rec.settings)
        except ValueError as exc:
            raise HTTPException(400, detail=str(exc)) from None
        await asyncio.to_thread(rec.save_settings, settings)
        return payload(rec)

    @router.get("/hub/recorder/size")
    async def size(request: Request) -> dict[str, Any]:
        admin(request)
        rec = recorder()
        report = await asyncio.to_thread(rec.store.size_report)
        return {**report, "keep_days": rec.keep_days, "writer": rec.stats()}

    return router
