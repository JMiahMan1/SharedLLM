"""Wake word tuning and calibration for hassmic Echos: what each sensitivity would do, and a bounded live test.

HomeHub already keeps each Echo's wake word sensitivity (``hassmic.HassmicManager.set_sensitivity``) and reads
its wake-up detections from its log (``hassmic.HassmicManager._note_detections``). This module adds, on top of
those, the parts the device page and Jarvis OS need to tune an Echo from what it actually hears:

* a **preview**: for every wanted or installed model, the pair it runs at now and the pair each sensitivity
  level would set it to -- computed from the cached manifests and ``hassmic.tuned``, without touching the Echo;
* a **calibration test**: a guided, bounded window (5 to 120 seconds, 30 by default) during which the Echo's
  log is watched for wake-up detections, so a person can say the wake word and see whether the Echo hears it
  and at what probability. One test runs per Echo at a time; it always ends -- at its deadline (``done``),
  when stopped (``stopped``), or with a clear failure (``failed``) -- and never retries itself;
* an **apply**: a chosen sensitivity and/or model set is applied through the very paths the device page uses
  (``set_sensitivity`` and ``ensure_models``), with a readback of what the Echo reports afterwards.

Nothing here invents values: the preview reads the same manifests the models were installed from, and the test
reads the same log lines the detections sensor reads. No secrets leave HomeHub, and no polling is unbounded.
"""
from __future__ import annotations

import asyncio
import contextlib
import time
from dataclasses import dataclass, field
from typing import Any

from services.homehub import hassmic
from services.homehub.core import HubError

#: How often a running calibration test looks at the Echo's log. Fixed: a test is bounded and never polls tighter.
CALIBRATION_POLL_S = 2.0
#: The shortest and longest window a test may ask for, and the window a test gets when none is asked for.
CALIBRATION_MIN_S = 5.0
CALIBRATION_DEFAULT_S = 30.0
CALIBRATION_MAX_S = 120.0
#: Wake-ups in the recent history (the detections sensor keeps 20) that read as "possibly too sensitive" when
#: no calibration test has run. Advice only: applying it is a separate, confirmed step.
FALSE_TRIGGER_COUNT = 10
#: When the Echo's log rotated mid-test, only this many of its newest lines are looked at: bounded, never the
#: whole log.
LOG_TAIL_LINES = 50
#: Seconds one log read may take (the microphone check gives it the same).
LOG_TIMEOUT_S = 20


class CalibrationBusy(hassmic.HassmicError):
    """A calibration test is already running for this Echo."""


@dataclass
class CalibrationSession:
    """One bounded look at live wake-up detections: the guided calibration test.

    ``running`` until its deadline (``done``), the caller stops it (``stopped``) or the Echo stops answering
    (``failed``); it never runs on forever. ``seen`` keeps the test from reporting a wake-up twice, and
    ``tail`` is the last log line when the test began, so wake-ups from before it are never counted.
    """

    seconds: float
    started_at: float  # wall clock (time.time) it began
    deadline: float  # loop time it ends by
    interval: float
    level: str | None = None  # the sensitivity the Echo was at when the test began
    detections: list[dict[str, Any]] = field(default_factory=list)  # what the test heard, oldest first
    status: str = "running"  # running | done | stopped | failed
    error: str | None = None
    finished_at: float | None = None
    task: asyncio.Task | None = None  # the runner, so stop() can end it at once
    seen: set[tuple] = field(default_factory=set)  # (at, wake_word, probability) already reported
    tail: str | None = None
    polls: int = 0

    def public(self, now: float | None = None) -> dict[str, Any]:
        """What the API and the UI show: status, the window, what was heard, and the guidance once it is over.

        ``now`` is the loop time (for the remaining seconds while running). A stopped or failed test carries no
        recommendation: what it heard is not the whole window.
        """
        out: dict[str, Any] = {
            "status": self.status,
            "seconds": self.seconds,
            "interval": self.interval,
            "started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(self.started_at)),
            "level": self.level,
            "level_label": hassmic.SENSITIVITY_OPTIONS.get(self.level) if self.level is not None else None,
            "detections": list(reversed(self.detections)),  # newest first, as the detections sensor shows them
            "count": len(self.detections),
            "error": self.error,
            "polls": self.polls,
        }
        if self.status == "running":
            out["remaining_s"] = round(max(0.0, self.deadline - (now if now is not None else self.deadline)), 1)
        else:
            out["finished_at"] = (time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(self.finished_at))
                                  if self.finished_at else None)
            if self.status == "done":
                out["recommendation"] = recommend_sensitivity(self.detections, self.level,
                                                              tested=len(self.detections))
        return out


def level_previews(cutoff: float, window: int) -> dict[str, dict[str, Any]]:
    """What each sensitivity level would set ``(probability_cutoff, sliding_window_size)`` to, from a published
    pair. Pure arithmetic over ``hassmic.tuned``: nothing here touches an Echo or its entry."""
    out: dict[str, dict[str, Any]] = {}
    for level in hassmic.SENSITIVITY_OPTIONS:
        c, w = hassmic.tuned(cutoff, window, level)
        out[level] = {"cutoff": c, "window": w}
    return out


def recommend_sensitivity(detections: list[dict[str, Any]], level: str | None, *,
                          tested: int | None = None) -> dict[str, Any]:
    """What the wake-ups heard say about this Echo's sensitivity, and what to change it to. Pure.

    ``tested`` is how many wake-ups a bounded calibration test saw; ``None`` means no test ran and only the
    recent history speaks. A test that heard nothing while the wake word was said means the cutoff sits too
    high; a long run of wake-ups nobody asked for means it sits too low. The answer is advice: applying it is
    a separate, confirmed step.
    """
    current = level or "standard"
    if tested is not None:
        if tested > 0:
            return {"level": current, "changed": False,
                    "reason": (f"The Echo heard the wake word {tested} time{'' if tested == 1 else 's'} during "
                               f"the test; its sensitivity works.")}
        if current == "most":
            return {"level": "most", "changed": False,
                    "reason": ("The Echo heard nothing even at Most sensitive. The setting cannot go further; a "
                               "voice the model was not trained on may need a household-trained model.")}
        nxt = "more" if current == "standard" else "most"
        return {"level": nxt, "changed": True,
                "reason": (f"The Echo heard nothing while the wake word was said, so it listens too tightly. "
                           f"{hassmic.SENSITIVITY_OPTIONS[nxt]} lowers each model's cutoff.")}
    if len(detections) >= FALSE_TRIGGER_COUNT:
        return {"level": "standard", "changed": current != "standard",
                "reason": (f"{len(detections)} wake-ups are in the recent history. If many of them were not "
                           f"asked for, the setting is too sensitive: Standard raises each model's cutoff back.")}
    return {"level": current, "changed": False,
            "reason": ("Nothing in the recent wake-ups says the sensitivity is wrong. Run a calibration test to "
                       "check it against the wake word actually being said.")}


async def _log_lines(web: Any) -> list[str]:
    """The Echo's log lines (blank ones dropped), read the way the microphone check reads them."""
    status, data = await web.call("GET", "/api/log/0", timeout=LOG_TIMEOUT_S)
    if status != 200:
        raise hassmic.HassmicError(f"the Echo's log answered {status}")
    return [ln for ln in data.decode("utf-8", "replace").splitlines() if ln.strip()]


def _after_tail(lines: list[str], tail: str | None) -> list[str]:
    """The log lines after ``tail``; when the log rotated past it, its newest ``LOG_TAIL_LINES`` (bounded)."""
    if tail is None:
        return []
    seen = next((i for i in range(len(lines) - 1, -1, -1) if lines[i] == tail), None)
    return lines[-LOG_TAIL_LINES:] if seen is None else lines[seen + 1:]


async def snapshot(mgr: Any) -> dict[str, Any]:
    """The calibration data for one Echo: what it runs now, what each level would do, and the recent wake-ups.

    Reads only: the Echo's last reported state (``mgr.mww``), the cached manifests and the detection history.
    Nothing here writes to the Echo, its entry or its models; a model whose manifest the cache has not seen
    simply has no published values or previews.
    """
    entry = mgr.driver.entry
    try:
        level = mgr._sensitivity_level()
    except hassmic.HassmicError:
        level = None
    try:
        wanted = hassmic.wake_models_option(entry.options or {})
    except hassmic.HassmicError:
        wanted = []
    try:
        cache = mgr._cache()
    except hassmic.HassmicError:
        cache = None
    installed = mgr._installed()
    models = []
    for model_id in sorted(set(wanted) | set(installed)):
        have = installed.get(model_id)
        published = previews = None
        if cache is not None:
            try:
                manifest, _model = await cache.get(model_id)
                cutoff, window = hassmic.published_point(model_id, manifest)
                published = {"cutoff": round(cutoff, 2), "window": window}
                previews = level_previews(cutoff, window)
            except Exception:
                pass  # not cached yet (or a malformed manifest): the values are unknown, not an error
        models.append({
            "id": model_id,
            "name": str((have or {}).get("name") or model_id),
            "installed": have is not None,
            "wanted": model_id in wanted,
            "current": ({"cutoff": have.get("cutoff"), "window": have.get("window")} if have else None),
            "published": published,
            "previews": previews,
        })
    session: CalibrationSession | None = mgr.calibration
    tested = len(session.detections) if session is not None and session.status == "done" else None
    return {
        "name": mgr.name,
        "title": mgr.title,
        "engine": mgr.engine,
        "sensitivity": {
            "level": level,
            "label": hassmic.SENSITIVITY_OPTIONS.get(level) if level is not None else None,
            "managed": level is not None,
            "options": [{"level": k, "label": v} for k, v in hassmic.SENSITIVITY_OPTIONS.items()],
        },
        "models": models,
        "wanted": wanted,
        "installed": mgr.installed_models(),
        "missing": [m for m in wanted if m not in installed],
        "detections": list(reversed(mgr.detections)),
        "recommendation": recommend_sensitivity(mgr.detections, level, tested=tested),
        "test": session.public(asyncio.get_running_loop().time()) if session is not None else None,
    }


async def start(mgr: Any, seconds: Any = None) -> CalibrationSession:
    """Begin a bounded calibration test for this Echo: watch its log for wake-ups for ``seconds`` (clamped to
    5-120, 30 by default).

    One test per Echo at a time. The Echo must be reachable now: its log is read once as the baseline, so a
    test never reports wake-ups that happened before it began.
    """
    if mgr.calibration is not None and mgr.calibration.status == "running":
        raise CalibrationBusy("a calibration test is already running; stop it before starting another")
    window = CALIBRATION_DEFAULT_S if seconds is None else seconds
    if isinstance(window, bool) or not isinstance(window, int | float) or window != window \
            or window in (float("inf"), float("-inf")):
        raise HubError("the calibration window must be a number of seconds")
    window = min(max(float(window), CALIBRATION_MIN_S), CALIBRATION_MAX_S)
    web = mgr._require_web()
    lines = await _log_lines(web)
    # Reading the baseline log awaits, so a second caller may have claimed the Echo meanwhile: check again
    # right before the session is set (no await follows, so two tests can never run on one Echo).
    if mgr.calibration is not None and mgr.calibration.status == "running":
        raise CalibrationBusy("a calibration test is already running; stop it before starting another")
    try:
        level = mgr._sensitivity_level()
    except hassmic.HassmicError:
        level = None
    loop = asyncio.get_running_loop()
    session = CalibrationSession(
        seconds=window,
        started_at=time.time(),
        deadline=loop.time() + window,
        interval=CALIBRATION_POLL_S,
        level=level,
        seen={(d.get("at"), d.get("wake_word"), d.get("probability")) for d in mgr.detections},
        tail=lines[-1] if lines else None,
    )
    mgr.calibration = session
    session.task = mgr._spawn(run(mgr, session), "calibration")
    return session


def stop(mgr: Any) -> CalibrationSession | None:
    """End the running test at once. Idempotent: with nothing running it answers the last session, or None."""
    session: CalibrationSession | None = mgr.calibration
    if session is None or session.status != "running":
        return session
    session.status = "stopped"
    session.finished_at = time.time()
    task = session.task
    if task is not None and not task.done():
        task.cancel()
    return session


def status(mgr: Any) -> dict[str, Any] | None:
    """The running or last test's public view, or None when no test has run for this Echo."""
    session: CalibrationSession | None = mgr.calibration
    if session is None:
        return None
    return session.public(asyncio.get_running_loop().time())


async def run(mgr: Any, session: CalibrationSession) -> None:
    """Watch the Echo's log until the session's deadline; every new wake-up line is reported once.

    Fixed cadence (``session.interval``), hard deadline, no retries: an Echo that stops answering fails the
    test with its own words instead of polling forever. What the test hears also joins the Echo's shared
    detection history (best effort), so the detections sensor and the test agree.
    """
    loop = asyncio.get_running_loop()
    try:
        while session.status == "running" and loop.time() < session.deadline:
            await asyncio.sleep(session.interval)
            if session.status != "running" or loop.time() >= session.deadline:
                break
            session.polls += 1
            web = mgr._require_web()
            lines = await _log_lines(web)
            new = _after_tail(lines, session.tail)
            if lines:
                session.tail = lines[-1]
            found = [d for d in hassmic.parse_wake_detections(new)
                     if (d["at"], d["wake_word"], d["probability"]) not in session.seen]
            if found:
                installed = mgr._installed()
                by_name = {str(m.get("name") or ""): m for m in installed.values()}
                for d in found:
                    session.seen.add((d["at"], d["wake_word"], d["probability"]))
                    model = by_name.get(d["wake_word"])  # the same annotation the detections sensor makes
                    if model is not None:
                        d["model"] = model.get("id")
                        if isinstance(model.get("cutoff"), int | float):
                            d["cutoff"] = model["cutoff"]
                session.detections.extend(found)
                with contextlib.suppress(Exception):
                    mgr._note_detections(new)
        if session.status == "running":
            session.status = "done"
    except asyncio.CancelledError:
        if session.status == "running":  # closed with the manager rather than stopped by a person
            session.status = "stopped"
        raise
    except Exception as exc:
        if session.status == "running":
            session.status = "failed"
            session.error = str(exc) or type(exc).__name__
            mgr.log.warning("hassmic %s: the calibration test failed: %s", mgr.name, session.error)
    finally:
        if session.finished_at is None:
            session.finished_at = time.time()


def _models_choice(models: Any) -> list[str]:
    """The model list an apply carries, checked the way ``echo_wake_models`` is (ids, deduped, at most 16)."""
    if not isinstance(models, list):
        raise HubError("models must be a list of wake word model ids")
    out: list[str] = []
    for item in models:
        if not isinstance(item, str) or not hassmic.MODEL_ID.match(item.strip()):
            raise HubError(f"models: {item!r} is not a model id")
        if item.strip() and item.strip() not in out:
            out.append(item.strip())
    if len(out) > 16:
        raise HubError("models: an Echo holds at most 16 models")
    return out


async def apply(mgr: Any, sensitivity: Any = None, models: Any = None) -> dict[str, Any]:
    """Apply a chosen sensitivity and/or model set through the paths the device page uses, and read it back.

    The sensitivity goes through ``hassmic.HassmicManager.set_sensitivity`` (the device page's select) and the
    models through the entry option ``echo_wake_models`` plus ``ensure_models`` (the device page's checkboxes):
    no second way to set either. ``readback`` is a fresh ``snapshot`` so the caller can confirm what stuck.
    """
    level = None
    if sensitivity is not None:
        level = hassmic._sensitivity_key(str(sensitivity))
        if level is None:
            raise HubError(f"{sensitivity!r} is not a wake word sensitivity: "
                           f"{', '.join(hassmic.SENSITIVITY_OPTIONS.values())}")
    wanted = None
    if models is not None:
        wanted = _models_choice(models)
    if level is None and wanted is None:
        raise HubError("nothing to apply: choose a sensitivity, a set of models, or both")
    mgr._require_web()  # nothing is saved for an Echo HomeHub cannot reach: the choice would only look applied
    added: list[str] = []
    if wanted is not None:
        entry = mgr.driver.entry
        entry.options = {**dict(entry.options or {}), "echo_wake_models": wanted}
        store = getattr(mgr.hub, "store", None)
        if store is not None and hasattr(store, "save_config_entry"):
            store.save_config_entry(entry)
        async with mgr._busy:
            added = await mgr.ensure_models()
    if level is not None:
        # set_sensitivity takes its own (non-reentrant) lock, re-checks the level, saves the option and tunes.
        await mgr.set_sensitivity(hassmic.SENSITIVITY_OPTIONS[level])
    mgr.log.info("hassmic %s: calibration applied (sensitivity=%s, models=%s)", mgr.name, level, wanted)
    return {"applied": {"sensitivity": level, "models": wanted, "added": added}, "readback": await snapshot(mgr)}
