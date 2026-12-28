"""A hassmic Echo's health and diagnostics: one read-only snapshot per device (``GET /hub/devices/{id}/hassmic``).

Everything here comes from state HomeHub already holds:

* the ESPHome driver's ``device_info`` (firmware version and model), its entities (the ``update`` entity's
  offered version) and its :class:`~services.homehub.esphome_restarts.RestartMonitor` (restarts, drops, the
  node's own reset reason and its recent error/warning log lines);
* the hassmic settings-API manager (``hassmic.HassmicManager``): wake engine, installed and wanted wake
  models, sensitivity and the reasons each of them may carry, the arbitration network key and the settings
  login, the microphone episode and the installed 60-second microphone check.

Nothing here opens a connection, asks the Echo anything or reads a file: a snapshot costs no network work, so
a page may poll it freely. A refresh is the manager's own reconcile loop (``HassmicManager.reconcile_s``).

**What it never says.** No keys, PSKs, tokens or the fleet network key. :func:`_scrub` also keeps a reason
string from carrying one through. The address is the Echo's own LAN address, which its device page already
shows; ``web_url`` is built from that address and holds no credential (each login is a fresh vouch).

**Severity.** ``offline``: the node is not connected to HomeHub, so nothing about it is known. ``degraded``:
connected, but something stops it hearing its wake word or keeps HomeHub from managing it (a dead microphone
stream, no arbitration network key, no settings-API login, wanted wake models missing, a setting's failure
reason). ``unknown``: connected but not yet read (the settings API was never reached, so the engine and models
are unknown). ``ok`` otherwise.

**Notices.** :func:`maybe_notify` sends one admin notice for an Echo that is ``degraded`` or ``offline``, and
never twice for one episode: the notice's ``once`` key is the entry and the episode, and repeats are rate
limited by :data:`NOTICE_COOLDOWN_S` so an Echo that flaps cannot spam the admins. An ``offline`` notice waits
:data:`OFFLINE_NOTIFY_GRACE_S` of continuous offline first, so a brief reconnect blip is not reported. A
``degraded`` notice waits :data:`DEGRADED_NOTIFY_GRACE_S` of continuous degraded state first, so a single
transient poll (for example one missed arbitration beacon) is not reported. The live snapshot severity is still
reported immediately. A snapshot that is ``ok`` again clears active episode tracking (keeping a cooldown marker
while the cooldown is active) so the next episode notifies once more. The manager evaluates the snapshot and
this notice in its own background loop (after each reconcile and microphone check) and when the Echo
disconnects, using only state the hub already holds; the admin API is not needed for an alert to fire.
"""
from __future__ import annotations

import asyncio
import re
import time
from typing import Any

#: How many bounded errors/warnings one snapshot carries.
MAX_ERRORS = 8
#: The longest one error line may be.
ERROR_CHARS_MAX = 240
#: A notice for one Echo at most this often while it stays degraded or offline.
NOTICE_COOLDOWN_S = 6 * 3600
#: How long an Echo must stay offline before an offline notice fires (a brief reconnect blip is not an episode).
OFFLINE_NOTIFY_GRACE_S = 90
#: How long an Echo must stay degraded before a degraded notice fires (a single transient poll is not an episode).
DEGRADED_NOTIFY_GRACE_S = 300.0
#: The states a snapshot may have.
SEVERITIES = ("ok", "degraded", "offline", "unknown")
#: Where the notice bookkeeping lives in the hub's store.
NOTICE_KV_KEY = "hassmic_health_notices"
#: Anything that looks like a secret in a reason or a log line: a key, PSK or token in the codebase's spellings.
_SECRET = re.compile(r"([\w.-]*(?:psk|key|token|secret|password|bearer)[\w.-]*\s*[:=]\s*)\S+", re.IGNORECASE)
_SECRET_URL = re.compile(r"(https?://[^/\s:@]+):[^/\s@]+@", re.IGNORECASE)


def _scrub(text: Any) -> str | None:
    """A reason or log line with anything that looks like a secret taken out and its length bounded."""
    if text is None:
        return None
    out = str(text).strip()
    if not out:
        return None
    out = _SECRET_URL.sub(r"\1@", out)
    out = _SECRET.sub(r"\1[hidden]", out)
    return out[:ERROR_CHARS_MAX]


def _iso(ts: Any) -> str | None:
    if not ts:
        return None
    try:
        return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(float(ts)))
    except (TypeError, ValueError, OSError):
        return None


def _entity_state(hub: Any, manager: Any, key: str) -> tuple[Any, dict[str, Any]] | None:
    """``(state, attributes)`` of one of the Echo's management entities, when HomeHub published it."""
    ent = manager._entity(key) if manager is not None else None
    if ent is None:
        return None
    st = hub.states.get(getattr(ent, "entity_id", ""))
    if st is None:
        return None
    attrs = getattr(st, "attributes", None)
    return st.state, dict(attrs or {}) if isinstance(attrs, dict) else {}


def _wake_snapshot(hub: Any, manager: Any) -> dict[str, Any]:
    """What the Echo hears a wake word with, and what HomeHub wanted for it."""
    from services.homehub import hassmic

    out: dict[str, Any] = {
        "engine": None, "engine_label": None, "online_updates": None,
        "installed_models": [], "wanted_models": [], "missing_models": [],
        "sensitivity": None, "sensitivity_label": None,
        "sensitivity_reason": None, "models_reason": None, "last_detection": None,
    }
    if manager is None:
        return out
    engine = getattr(manager, "engine", None)
    out["engine"] = engine
    out["engine_label"] = hassmic.ENGINE_OPTIONS.get(str(engine or "")) or None
    out["online_updates"] = getattr(manager, "online_updates", None)
    with_reason = []
    out["installed_models"] = manager.installed_models()
    try:
        out["wanted_models"] = hassmic.wake_models_option(manager.driver.entry.options)
    except hassmic.HassmicError as exc:  # a bad option value: reported, never raised out of a health snapshot
        out["models_reason"] = _scrub(str(exc))
        with_reason.append(out["models_reason"])
    out["missing_models"] = [m for m in out["wanted_models"] if m not in out["installed_models"]]
    level = manager._sensitivity_level()
    out["sensitivity"] = level
    out["sensitivity_label"] = hassmic.SENSITIVITY_OPTIONS.get(str(level or "")) or None
    out["sensitivity_reason"] = _scrub(getattr(manager, "sensitivity_reason", None))
    if out["models_reason"] is None:
        out["models_reason"] = _scrub(getattr(manager, "models_reason", None))
    got = _entity_state(hub, manager, "hassmic_wake_detections")
    if got is not None:
        dets = got[1].get("detections")
        if isinstance(dets, list) and dets and isinstance(dets[0], dict):
            d = dets[0]
            out["last_detection"] = {"at": d.get("at"), "wake_word": d.get("wakeWord"),
                                     "probability": d.get("probability")}
    return out


def _mic_snapshot(hub: Any, manager: Any) -> dict[str, Any]:
    """The microphone: what the entity says (on when its stream is dead), why, and the reboot HomeHub tried."""
    out: dict[str, Any] = {"state": None, "reason": None, "dead_since": None, "last_automatic_reboot": None}
    got = _entity_state(hub, manager, "hassmic_microphone")
    if got is not None:
        out["state"] = str(got[0])
        out["reason"] = _scrub(got[1].get("reason"))
        out["last_automatic_reboot"] = got[1].get("last_automatic_reboot")
    episode = getattr(manager, "mic", None) if manager is not None else None
    out["dead_since"] = _iso(getattr(episode, "since", None))
    return out


def _restarts_snapshot(driver: Any) -> dict[str, Any]:
    """The node's own restart history (``esphome_restarts.py``): the newest event, its cause, the counts."""
    out: dict[str, Any] = {"supported": False, "connected": None, "last": None, "counts_24h": None,
                           "reset_reason": None, "uptime": None, "missing_sensors": []}
    mon = getattr(driver, "restarts", None)
    if mon is None or not hasattr(mon, "public"):
        return out
    out["supported"] = True
    try:
        pub = mon.public(lines=0)
    except Exception:  # a monitor that cannot answer is not evidence the Echo is unhealthy
        return out
    out["connected"] = pub.get("connected")
    counts = pub.get("counts_24h") or {}
    out["counts_24h"] = {str(k): int(v) for k, v in counts.items() if isinstance(v, int)}
    current = pub.get("current") or {}
    out["uptime"] = current.get("uptime")
    out["reset_reason"] = _scrub(current.get("reset_reason"))
    events = [e for e in pub.get("events") or [] if isinstance(e, dict)]
    if events:
        last = events[0]
        out["last"] = {"at": last.get("at"), "kind": last.get("kind"),
                       "summary": _scrub(last.get("summary")), "cause": _scrub(last.get("cause")),
                       "downtime_s": last.get("downtime_s")}
        out["reset_reason"] = out["reset_reason"] or _scrub(last.get("reset_reason"))
    guidance = pub.get("guidance")
    if isinstance(guidance, dict):
        out["missing_sensors"] = [str(m) for m in guidance.get("missing") or []]
    return out


def _recent_errors(driver: Any, manager: Any, restarts: dict[str, Any], wake: dict[str, Any],
                   mic: dict[str, Any]) -> list[dict[str, str]]:
    """Bounded, newest first: the reasons HomeHub already has, then the node's own error/warning log lines."""
    out: list[dict[str, str]] = []

    def add(source: str, text: Any) -> None:
        line = _scrub(text)
        if line and len(out) < MAX_ERRORS:
            out.append({"source": source, "text": line})

    add("hassmic", getattr(manager, "reason", None) if manager is not None else None)
    add("microphone", mic.get("reason"))
    add("wake models", wake.get("models_reason"))
    add("wake sensitivity", wake.get("sensitivity_reason"))
    last = restarts.get("last") or {}
    if last.get("cause"):
        add("restarts", f"{last.get('summary') or 'Restarted'}: {last['cause']}")
    mon = getattr(driver, "restarts", None)
    if mon is not None and hasattr(mon, "public"):
        try:
            lines = mon.public(lines=20).get("recent_lines") or []
        except Exception:
            lines = []
        for row in reversed(lines):  # the buffer is oldest first
            if len(row) >= 3 and str(row[1]).lower() in ("error", "warning", "critical"):
                add(str(row[1]).lower(), row[2])
    return out


def _host_info(driver: Any, manager: Any) -> dict[str, Any]:
    """Where the Echo is on the LAN and how HomeHub reaches it. Never a credential."""
    return {"host": getattr(driver, "host", None) or None,
            "port": getattr(driver, "port", None),
            "has_web_login": bool(getattr(manager, "logged_in", False)) if manager is not None else False}


def _firmware(driver: Any) -> dict[str, Any]:
    info = getattr(driver, "_device_info", None)
    return {"version": getattr(info, "esphome_version", None) or None,
            "model": getattr(info, "project_name", None) or getattr(info, "model", None) or None}


def _online_updates(hub: Any, driver: Any) -> dict[str, Any]:
    """What the Echo's ``update`` entity says about the firmware it runs and one offered (``echo_ota.py``)."""
    out: dict[str, Any] = {"available": None, "installed_version": None, "latest_version": None}
    for ent in getattr(driver, "entities", None) or []:
        if getattr(ent, "domain", "") != "update":
            continue
        st = hub.states.get(getattr(ent, "entity_id", ""))
        if st is None:
            continue
        attrs = getattr(st, "attributes", None) or {}
        out["available"] = str(st.state).lower() == "on"
        out["installed_version"] = attrs.get("installed_version")
        out["latest_version"] = attrs.get("latest_version")
        break
    return out


def _manager_for(hub: Any, device: Any) -> tuple[Any, Any] | None:
    """``(driver, manager)`` for a device an ESPHome driver with a hassmic manager serves; None otherwise."""
    for entry_id in getattr(device, "config_entries", None) or []:
        driver = hub.drivers.get(entry_id)
        manager = getattr(driver, "hassmic", None) if driver is not None else None
        if manager is not None:
            return driver, manager
    return None


def device_for_entry(hub: Any, entry_id: Any) -> Any:
    """The hub's device served by one config entry, when it has one."""
    if not entry_id:
        return None
    for device in (getattr(hub, "devices", None) or {}).values():
        if entry_id in (getattr(device, "config_entries", None) or []):
            return device
    return None


def snapshot(hub: Any, device: Any) -> dict[str, Any] | None:
    """One Echo's health, or None when no driver with a hassmic manager serves the device.

    Every branch tolerates a partly loaded entry: what is not known yet is None, never an exception.
    """
    found = _manager_for(hub, device)
    if found is None:
        return None
    driver, manager = found
    return build(hub, device, driver, manager)


def build(hub: Any, device: Any, driver: Any, manager: Any) -> dict[str, Any]:
    """The snapshot body for one Echo: severity, reasons, and each area its device page shows."""
    reasons: list[str] = []
    seen: set[str] = set()

    def add_reason(text: Any, *, issue: Any = None) -> None:
        shown = str(text).strip() if text else ""
        key = str(issue).strip() if issue else shown
        if not shown or key in seen or shown in reasons:
            return
        reasons.append(shown)
        seen.add(key)

    restarts = _restarts_snapshot(driver)
    wake = _wake_snapshot(hub, manager)
    mic = _mic_snapshot(hub, manager)
    in_network = bool(getattr(manager, "in_network", False))
    logged_in = bool(getattr(manager, "logged_in", False))
    manager_reason = _scrub(getattr(manager, "reason", None))
    mic_dead = mic.get("state") == "on" or bool(mic.get("dead_since"))

    if not getattr(driver, "connected", False):
        severity = "offline"
        add_reason("It is not connected to HomeHub, so nothing about it is known until it reconnects.")
        add_reason(manager_reason)
    else:
        if mic_dead:
            add_reason(mic.get("reason") or "Its microphone stream delivers nothing, so it hears no wake word.",
                       issue=mic.get("reason"))
        if not in_network:
            add_reason(manager_reason or "HomeHub does not hold its arbitration network key.", issue=manager_reason)
        if not logged_in:
            add_reason("HomeHub is not logged in to its settings API, so its wake word settings cannot be read.")
        if wake["missing_models"]:
            add_reason(f"Its wanted wake word models are not installed: {', '.join(wake['missing_models'])}.")
        if wake["models_reason"]:
            add_reason(f"Its wake word models: {wake['models_reason']}", issue=wake["models_reason"])
        if wake["sensitivity_reason"]:
            add_reason(f"Its wake word sensitivity: {wake['sensitivity_reason']}", issue=wake["sensitivity_reason"])
        if reasons or manager_reason:
            severity = "degraded"
            if manager_reason and manager_reason not in seen:
                reasons.insert(0, manager_reason)
                seen.add(manager_reason)
        elif wake["engine"] is None or mic.get("state") is None:
            severity = "unknown"
            add_reason("HomeHub has not read its settings yet (it does so every few minutes).")
        else:
            severity = "ok"
    return {
        "supported": True,
        "device_id": getattr(device, "id", None),
        "entry_id": getattr(getattr(driver, "entry", None), "entry_id", None),
        "name": getattr(device, "display_name", None) or getattr(driver, "device_name", None),
        "severity": severity,
        "reasons": reasons[:MAX_ERRORS],
        "checked_at": _iso(time.time()),
        "reachable": bool(getattr(driver, "connected", False)),
        "firmware": _firmware(driver),
        "online_updates": _online_updates(hub, driver),
        "wake": wake,
        "arbitration": {"in_network": in_network, "logged_in": logged_in},
        "microphone": mic,
        "network": _host_info(driver, manager),
        "restarts": restarts,
        "errors": _recent_errors(driver, manager, restarts, wake, mic),
    }


def list_snapshots(hub: Any) -> dict[str, Any]:
    """Every Echo's snapshot (``{"devices": [...], "checked_at": ...}``), for a page listing them all."""
    devices = []
    for device in hub.devices.values():
        try:
            snap = snapshot(hub, device)
        except Exception:  # one broken entry must never hide the others
            continue
        if snap is not None:
            devices.append(snap)
    return {"devices": devices, "checked_at": _iso(time.time())}


def _episode(snap: dict[str, Any]) -> str:
    """What makes one degraded/offline episode distinct: its severity and the last restart it saw."""
    last = (snap.get("restarts") or {}).get("last") or {}
    return f"{snap.get('severity')}:{last.get('at') or 'none'}"


def _store(hub: Any) -> Any:
    store = getattr(hub, "store", None)
    if store is None or not hasattr(store, "get_kv") or not hasattr(store, "set_kv"):
        return None
    return store


def _notify_lock(hub: Any) -> asyncio.Lock:
    """Per-hub lock so concurrent maybe_notify calls never duplicate or clobber notices."""
    lock = getattr(hub, "_hassmic_health_notify_lock", None)
    if not isinstance(lock, asyncio.Lock):
        lock = asyncio.Lock()
        hub._hassmic_health_notify_lock = lock
    return lock


def _issue_and_fix(snap: dict[str, Any]) -> tuple[str, str]:
    """A concise (title_suffix, body) naming the primary problem and a concrete fix."""
    reasons = [str(r) for r in (snap.get("reasons") or []) if str(r).strip()]
    reason_text = " ".join(reasons).lower()
    mic = snap.get("microphone") or {}
    wake = snap.get("wake") or {}
    arb = snap.get("arbitration") or {}
    severity = snap.get("severity")

    if severity == "offline":
        detail = reasons[0] if reasons else "It is not connected to HomeHub."
        body = (
            f"{detail} "
            "Check that the Echo has power and Wi-Fi, then wait for it to reconnect. "
            "If it stays offline, reboot the Echo."
        )
        return "offline", body

    mic_dead = mic.get("state") == "on" or bool(mic.get("dead_since"))
    if mic_dead:
        detail = str(mic.get("reason") or (reasons[0] if reasons else "Its microphone stream is not delivering audio."))
        body = (
            f"{detail} "
            "The Echo cannot hear its wake word while the microphone is not streaming. "
            "Reboot the Echo; if it keeps happening, check its logs on the device page."
        )
        return "microphone not streaming", body

    if "arbitration beacon" in reason_text:
        detail = reasons[0] if reasons else "HomeHub has not heard this Echo's arbitration beacon."
        if "28930" not in detail:
            detail = detail.rstrip(".") + " (HomeHub listens for its arbitration beacon on UDP 28930)."
        body = (
            f"{detail} "
            "Check the Echo's Wi-Fi connection and that it is on the same network as HomeHub. "
            "If it does not recover, reboot the Echo."
        )
        return "arbitration beacon missing", body

    missing = wake.get("missing_models") or []
    if missing:
        names = ", ".join(str(m) for m in missing)
        body = (
            f"Its wanted wake word models are not installed: {names}. "
            "Re-sync or reinstall the wake-word models from Devices, then confirm the Echo hears its wake word."
        )
        return "wake-word models missing", body

    if not arb.get("logged_in", True):
        detail = "HomeHub is not logged in to its settings API, so its wake word settings cannot be read."
        for r in reasons:
            lower = r.lower()
            if "settings api" in lower or "logged in" in lower or "login" in lower:
                detail = r
                break
        body = (
            f"{detail} "
            "Check the Echo's credentials or re-authenticate it in Devices, then confirm its settings load."
        )
        return "wake-word settings unreachable", body

    if not arb.get("in_network", True):
        detail = reasons[0] if reasons else "HomeHub does not hold this Echo's arbitration network key."
        body = (
            f"{detail} "
            "Check the Echo's Wi-Fi connection and reboot the Echo. "
            "If it does not rejoin, re-provision the Echo's network key from Devices."
        )
        return "arbitration network key missing", body

    if wake.get("models_reason"):
        detail = str(wake["models_reason"])
        body = (
            f"Its wake word models reported a problem: {detail} "
            "Re-sync or reinstall the wake-word models from Devices, then check the Echo's wake-word settings."
        )
        return "wake-word models problem", body

    if wake.get("sensitivity_reason"):
        detail = str(wake["sensitivity_reason"])
        body = (
            f"Its wake word sensitivity reported a problem: {detail} "
            "Check the wake-word sensitivity in Devices and adjust or re-apply it."
        )
        return "wake-word sensitivity problem", body

    detail = reasons[0] if reasons else "HomeHub detected a health problem with this Echo."
    body = (
        f"{detail} "
        "Open the Echo's device page in Devices to see the full health details, then reboot the Echo if it does not recover."
    )
    return "degraded", body


async def maybe_notify(hub: Any, snap: dict[str, Any], *, notifier: Any = None,
                       now: float | None = None) -> bool:
    """One admin notice for a degraded or offline Echo; True when one was sent.

    De-duplicated per entry and episode (the ``once`` key), rate limited by :data:`NOTICE_COOLDOWN_S`, and
    cleared once the Echo is ``ok`` again so a later episode notifies once more. An offline or degraded alert is
    held for :data:`OFFLINE_NOTIFY_GRACE_S` / :data:`DEGRADED_NOTIFY_GRACE_S` of continuous bad state first so a
    brief reconnect blip or a single transient poll does not notify; the live snapshot severity is unaffected. A
    hub without a store, or a notice telemetry refused, simply sends nothing and says nothing: health is never
    changed by a notice.
    """
    entry_id = str(snap.get("entry_id") or "")
    store = _store(hub)
    if not entry_id or store is None:
        return False
    async with _notify_lock(hub):
        at = time.time() if now is None else float(now)
        severity = snap.get("severity")
        if severity not in ("degraded", "offline"):
            doc = store.get_kv(NOTICE_KV_KEY, {}) or {}
            if isinstance(doc, dict) and entry_id in doc:
                seen = doc.get(entry_id)
                latest = store.get_kv(NOTICE_KV_KEY, {}) or {}
                latest = dict(latest) if isinstance(latest, dict) else {}
                # A real notification was sent: keep a cooldown marker while the cooldown is active so a
                # rapid flap-reconnect-flap cannot spam. Sub-grace offline/degraded tracking (never notified)
                # is dropped entirely so the next blip starts a fresh grace window.
                keep: dict[str, Any] | None = None
                if isinstance(seen, dict) and "at" in seen:
                    try:
                        if at - float(seen.get("at") or 0) < NOTICE_COOLDOWN_S:
                            keep = {"at": seen["at"], "severity": seen.get("severity")}
                    except (TypeError, ValueError):
                        pass
                if keep is not None:
                    latest[entry_id] = keep
                else:
                    latest.pop(entry_id, None)
                store.set_kv(NOTICE_KV_KEY, latest)
            return False

        doc = store.get_kv(NOTICE_KV_KEY, {}) or {}
        doc = dict(doc) if isinstance(doc, dict) else {}
        seen = doc.get(entry_id) if isinstance(doc.get(entry_id), dict) else None
        episode = _episode(snap)

        # Offline grace period: require continuous offline before alerting, so a brief reconnect blip
        # (e.g. a 2-second ESPHome reconnect) does not fire a notification. The snapshot severity is
        # already "offline"; only the notification is deferred.
        if severity == "offline":
            offline_since = seen.get("offline_since") if seen is not None else None
            if offline_since is None:
                offline_since = at
                latest = store.get_kv(NOTICE_KV_KEY, {}) or {}
                latest = dict(latest) if isinstance(latest, dict) else {}
                base = dict(seen) if seen is not None else {}
                base.pop("degraded_since", None)
                base["offline_since"] = offline_since
                base["severity"] = severity
                latest[entry_id] = base
                store.set_kv(NOTICE_KV_KEY, latest)
                return False
            try:
                offline_since_f = float(offline_since)
            except (TypeError, ValueError):
                offline_since_f = at
            if at - offline_since_f < OFFLINE_NOTIFY_GRACE_S:
                return False

        # Degraded grace period: require continuous degraded before alerting, so a single transient poll
        # (e.g. one missed UDP 28930 arbitration beacon over Wi-Fi) does not fire a notification.
        if severity == "degraded":
            degraded_since = seen.get("degraded_since") if seen is not None else None
            if degraded_since is None:
                degraded_since = at
                latest = store.get_kv(NOTICE_KV_KEY, {}) or {}
                latest = dict(latest) if isinstance(latest, dict) else {}
                base = dict(seen) if seen is not None else {}
                base.pop("offline_since", None)
                base["degraded_since"] = degraded_since
                base["severity"] = severity
                latest[entry_id] = base
                store.set_kv(NOTICE_KV_KEY, latest)
                return False
            try:
                degraded_since_f = float(degraded_since)
            except (TypeError, ValueError):
                degraded_since_f = at
            if at - degraded_since_f < DEGRADED_NOTIFY_GRACE_S:
                return False

        if isinstance(seen, dict):
            if seen.get("episode") == episode:
                return False
            last_at = seen.get("at")
            if last_at is not None:
                try:
                    if at - float(last_at) < NOTICE_COOLDOWN_S:
                        return False
                except (TypeError, ValueError):
                    pass
        from services.common import notify

        problem, body = _issue_and_fix(snap)
        title = f"{snap.get('name') or 'An Echo'}: {problem}"
        payload = notify.notice(
            "@admins", "admin", title, body,
            link=notify.link("devices", hash="setup", focus=f"entry-{entry_id}"), priority=3,
            tag=f"admin:hassmic-health:{entry_id}", once=f"homehub:hassmic-health:{entry_id}:{episode}",
            kind="admin", audience="parents")
        try:
            if notifier is not None:
                await notifier(payload)
            else:
                await notify.send(payload)
        except Exception:
            return False
        # Re-read before saving so a concurrent update for another entry is not clobbered.
        latest = store.get_kv(NOTICE_KV_KEY, {}) or {}
        latest = dict(latest) if isinstance(latest, dict) else {}
        rec: dict[str, Any] = {"at": at, "episode": episode, "severity": severity}
        if severity == "offline":
            # Preserve when this offline episode started so the grace window is not reset by later calls.
            prev_offline_since = seen.get("offline_since") if isinstance(seen, dict) else None
            rec["offline_since"] = at if prev_offline_since is None else prev_offline_since
        if severity == "degraded":
            # Preserve when this degraded episode started so the grace window is not reset by later calls.
            prev_degraded_since = seen.get("degraded_since") if isinstance(seen, dict) else None
            rec["degraded_since"] = at if prev_degraded_since is None else prev_degraded_since
        latest[entry_id] = rec
        store.set_kv(NOTICE_KV_KEY, latest)
        return True
