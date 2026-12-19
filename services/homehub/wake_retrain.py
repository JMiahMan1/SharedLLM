"""A guided, voice-led retraining session for the household wake word.

The HomeHub pipeline is the only component that hears the raw satellite
utterance. A session drives the node through a fixed set of "say Hey Jarvis"
takes (style-matched to the recorder), saves each RAW utterance as a positive
wake-voice clip through the gateway's internal store, and gives spoken feedback
after every take. The transcript and the audio are never routed to the LLM and
never logged; the session state exposed to the UI carries counts and labels
only.
"""
from __future__ import annotations

import asyncio
import base64
import logging
import secrets
import time
from dataclasses import dataclass, field
from typing import Any

import aiohttp

from services.homehub import voice_pipeline
from services.homehub.core import DeviceUnavailable, HubError, utcnow

log = logging.getLogger("homehub.wake_retrain")

# The guided take plan: two per positive style (same styles as the recorder).
STYLES: tuple[str, ...] = ("normal", "quiet", "excited", "far", "natural")
TAKES_PER_STYLE = 2

# A whole session may not run forever; a single take may not either.
SESSION_TIMEOUT_S = 600.0
TAKE_TIMEOUT_S = 90.0
NEXT_TAKE_DELAY_S = 2.0
MAX_CONSECUTIVE_ERRORS = 3
# A take shorter than this is not useful training audio (it is usually noise).
MIN_TAKE_SECONDS = 0.8
# Hard cap sent to the store (the pipeline already caps capture at ~20 s).
MAX_TAKE_SECONDS = 15.0

_CANCEL_WORDS = {
    "stop", "stop it", "cancel", "cancel that", "cancel the session",
    "stop the session", "stop session", "never mind", "forget it", "quit", "abort",
}

_STYLE_TASKS = {
    "normal": "Say: Hey Jarvis — just like you're talking to me.",
    "quiet": "Say it quietly, like you don't want to wake anyone.",
    "excited": "Say it excited, like it's great news.",
    "far": "Step a few steps away, then say it like I'm across the room.",
    "natural": "Say it however feels natural, mid-sentence is fine.",
}


def _total() -> int:
    return len(STYLES) * TAKES_PER_STYLE


class RetrainError(Exception):
    """A user-facing session error (the message is safe to show)."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


@dataclass
class RetrainSession:
    """One guided session on one satellite for one person."""

    id: str
    satellite: str  # config-entry id (the stable key)
    voice_name: str
    person: str
    requested_by: str
    hub: Any
    state: str = "capturing"  # capturing | complete | cancelled | failed
    detail: str = ""
    started: float = field(default_factory=time.monotonic)
    updated: float = field(default_factory=time.monotonic)
    style_index: int = 0
    take_in_style: int = 0
    takes: list[dict[str, Any]] = field(default_factory=list)
    awaiting: bool = False
    run_id: str = ""
    captured: bool = False
    run_outcome: str = ""
    errors: int = 0
    turn_done: asyncio.Event = field(default_factory=asyncio.Event)
    task: asyncio.Task | None = None

    def public(self) -> dict[str, Any]:
        style = STYLES[self.style_index] if self.state == "capturing" and self.style_index < len(STYLES) else ""
        return {
            "session_id": self.id,
            "satellite": self.satellite,
            "satellite_name": self.voice_name,
            "person": self.person,
            "requested_by": self.requested_by,
            "state": self.state,
            "detail": self.detail,
            "style": style,
            "takes_done": len(self.takes),
            "takes_total": _total(),
            "takes": [dict(t) for t in self.takes],
            "started": utcnow().isoformat(),
            "updated": utcnow().isoformat(),
        }


# Active / recent session per satellite (entry_id). One satellite = one session.
_sessions: dict[str, RetrainSession] = {}


def _key(voice: Any) -> str:
    entry = getattr(getattr(voice, "driver", None), "entry", None)
    return str(getattr(entry, "entry_id", "") or "")


def _voice_for(hub: Any, satellite: str) -> voice_pipeline.SatelliteVoice:
    drv = hub.drivers.get(satellite)
    voice = getattr(drv, "voice", None)
    if not isinstance(voice, voice_pipeline.SatelliteVoice):
        raise RetrainError(404, "No such voice satellite")
    return voice


def _expired(session: RetrainSession) -> bool:
    return (time.monotonic() - session.started) > SESSION_TIMEOUT_S


def _finish_session(session: RetrainSession, state: str, detail: str) -> None:
    if session.state != "capturing":
        return
    session.state = state
    session.detail = detail
    session.awaiting = False
    session.updated = time.monotonic()
    log.info("wake retrain %s %s on %s (%s takes)", session.id, state, session.voice_name, len(session.takes))


def status_for(satellite: str) -> dict[str, Any] | None:
    session = _sessions.get(satellite)
    if session is None:
        return None
    if session.state == "capturing" and _expired(session):
        _finish_session(session, "failed", "the session timed out")
    return session.public()


def sessions() -> list[dict[str, Any]]:
    return [s.public() for s in _sessions.values()]


def eligible(hub: Any) -> list[dict[str, Any]]:
    """Every voice satellite with its eligibility for a retraining session."""
    out: list[dict[str, Any]] = []
    for drv in list(hub.drivers.values()):
        voice = getattr(drv, "voice", None)
        if not isinstance(voice, voice_pipeline.SatelliteVoice):
            continue
        if not (voice.is_satellite or voice.satellite_entity() is not None):
            continue
        st = voice.status()
        reasons: list[str] = []
        if not st.get("enabled"):
            reasons.append("the voice pipeline is turned off for it")
        if not (st.get("connected") and st.get("subscribed")):
            reasons.append("it is not connected")
        features = st.get("features") or []
        if "start_conversation" not in features:
            reasons.append("its firmware does not offer start conversation")
        # Configuration problems (STT / gateway / secret).
        try:
            problems = voice_pipeline.current_settings().problems()
        except HubError as exc:
            problems = [str(exc)]
        if problems:
            reasons.append("the voice pipeline is not set up: " + "; ".join(problems))
        if st.get("running"):
            reasons.append("a conversation is running on it")
        session = _sessions.get(st.get("entry_id") or "")
        if session is not None and session.state == "capturing":
            reasons.append("a retraining session is already running on it")
        out.append({
            "entry_id": st.get("entry_id"),
            "title": st.get("title"),
            "name": st.get("device_name"),
            "area": st.get("area"),
            "state": st.get("state"),
            "connected": st.get("connected"),
            "features": features,
            "eligible": not reasons,
            "reason": "; ".join(reasons),
            "session": session.public() if session is not None else None,
        })
    return sorted(out, key=lambda s: (s.get("title") or ""))


def start(hub: Any, satellite: str, person: str, requested_by: str = "") -> dict[str, Any]:
    """Start a guided retraining session (raises RetrainError on bad input/state)."""
    person = (person or "").strip().lower()
    if not person:
        raise RetrainError(400, "Pick a person first")
    voice = _voice_for(hub, satellite)
    existing = _sessions.get(satellite)
    if existing is not None and existing.state == "capturing":
        raise RetrainError(409, f"a retraining session is already running on {voice.name}")
    try:
        problems = voice_pipeline.current_settings().problems()
    except HubError as exc:
        raise RetrainError(503, f"the voice pipeline is not set up: {exc}") from exc
    if problems:
        raise RetrainError(503, "the voice pipeline is not set up: " + "; ".join(problems))
    if not voice.enabled:
        raise RetrainError(409, f"the voice pipeline is turned off for {voice.name}")
    if not voice.subscribed or voice.client is None:
        raise RetrainError(409, f"{voice.name} is not connected")
    if not voice.flags & int(voice_pipeline.VoiceAssistantFeature.START_CONVERSATION):
        raise RetrainError(409, "its firmware does not offer start conversation")
    if voice._run is not None:
        raise RetrainError(409, f"a conversation is running on {voice.name}")

    session = RetrainSession(
        id=secrets.token_hex(6),
        satellite=satellite,
        voice_name=voice.name,
        person=person,
        requested_by=requested_by,
        hub=hub,
    )
    _sessions[satellite] = session
    session.task = asyncio.create_task(_session_loop(session), name=f"wake_retrain:{voice.name}")
    log.info("wake retrain %s started on %s for %s (%s takes)", session.id, voice.name, person, _total())
    return session.public()


async def _session_loop(session: RetrainSession) -> None:
    try:
        voice = _voice_for(session.hub, session.satellite)
    except RetrainError as exc:
        _finish_session(session, "failed", str(exc))
        return
    while session.state == "capturing":
        if _expired(session):
            _finish_session(session, "failed", "the session timed out")
            return
        session.awaiting = True
        session.captured = False
        session.run_outcome = ""
        session.run_id = ""
        session.detail = ""
        session.turn_done = asyncio.Event()
        prompt = _prompt_for(session, len(session.takes))
        try:
            await voice.start_conversation({"start_message": prompt, "retrain_session": session.id})
        except (HubError, DeviceUnavailable) as exc:
            _finish_session(session, "failed", f"{voice.name}: {exc}")
            return
        session.updated = time.monotonic()
        try:
            await asyncio.wait_for(session.turn_done.wait(), timeout=TAKE_TIMEOUT_S)
        except TimeoutError:
            # The take never completed; stop the run so the satellite is freed.
            session.run_outcome = "timeout"
            try:
                voice._cancel_run("the retraining take timed out")
            except Exception:
                log.debug("wake retrain %s: cancel after timeout failed", session.id, exc_info=True)
        session.awaiting = False
        if session.state != "capturing":
            return
        if session.captured:
            session.errors = 0
            _advance(session)
            if session.state != "capturing":
                return
            await asyncio.sleep(NEXT_TAKE_DELAY_S)
            continue
        # Not captured: a missed/short take or a pipeline error. Retry a few times.
        session.errors += 1
        reason = session.detail or _outcome_reason(session.run_outcome)
        if session.errors >= MAX_CONSECUTIVE_ERRORS:
            _finish_session(session, "failed", reason)
            return
        session.detail = f"take did not land ({reason}); trying again"
        session.updated = time.monotonic()
        await asyncio.sleep(NEXT_TAKE_DELAY_S)


def _advance(session: RetrainSession) -> None:
    session.take_in_style += 1
    if session.take_in_style >= TAKES_PER_STYLE:
        session.take_in_style = 0
        session.style_index += 1
    if session.style_index >= len(STYLES):
        _finish_session(session, "complete", f"{len(session.takes)} takes saved for {session.person}")


def claim_run(voice: Any, run: Any) -> bool:
    """Mark a starting pipeline run as a retraining take (called at run start)."""
    if not _sessions:
        return False
    session = _sessions.get(_key(voice))
    if session is None or session.state != "capturing" or not session.awaiting:
        return False
    pending = getattr(voice, "_pending", None)
    extra = pending[1] if isinstance(pending, tuple) and len(pending) == 2 and isinstance(pending[1], dict) else {}
    if extra.get("retrain_session") != session.id:
        return False
    session.run_id = run.id
    session.updated = time.monotonic()
    return True


def run_finished(voice: Any, run: Any) -> None:
    """Wake the session loop when a retraining run ends (success or failure)."""
    if not _sessions:
        return
    session = _sessions.get(_key(voice))
    if session is None or session.state != "capturing":
        return
    if not getattr(run, "retrain", False) or session.run_id != run.id:
        return
    session.run_id = ""
    session.run_outcome = getattr(run, "outcome", "") or "error"
    session.turn_done.set()


async def observe(voice: Any, run: Any, text: str, pcm: bytes) -> str | None:
    """Handle a captured retraining utterance.

    Returns the spoken feedback string (and the caller speaks it instead of
    routing the turn to the LLM) when this run belongs to an active session;
    returns None for normal runs.
    """
    if not _sessions:
        return None
    session = _sessions.get(_key(voice))
    if session is None or session.state != "capturing":
        return None
    if not getattr(run, "retrain", False) or session.run_id != run.id:
        return None

    # This is this session's take: consume the pending marker so nothing else
    # (a follow-up) inherits it, and stop listening for this take.
    session.run_id = ""
    ctx = voice._context(run, consume_pending=False)
    voice._pending = None
    session.awaiting = False

    if _is_cancel(text):
        _finish_session(session, "cancelled", "stopped by voice")
        return "Okay, I've stopped the wake word session. The takes already saved are kept."
    if _expired(session):
        _finish_session(session, "failed", "the session timed out")
        return "The wake word session timed out. You can start it again from the settings page."

    clean = bytes(pcm or b"")
    seconds = len(clean) / voice_pipeline.BYTES_PER_S
    if seconds < MIN_TAKE_SECONDS:
        session.detail = "that take was too short to use"
        session.updated = time.monotonic()
        # Let the loop retry (captured stays False).
        return "I barely heard that one. Say 'Hey Jarvis' again for me."

    style = STYLES[session.style_index] if session.style_index < len(STYLES) else STYLES[-1]
    try:
        await _save_take(session, ctx, style, clean)
    except RetrainError as exc:
        _finish_session(session, "failed", str(exc))
        return "I couldn't save that take, so I've stopped the session. You can start it again from the settings page."
    except (aiohttp.ClientError, OSError) as exc:
        _finish_session(session, "failed", f"the gateway could not be reached: {type(exc).__name__}")
        return "I couldn't save that take, so I've stopped the session. You can start it again from the settings page."

    session.takes.append({
        "style": style,
        "index": len(session.takes) + 1,
        "ok": True,
        "seconds": round(seconds, 2),
        "at": utcnow().isoformat(),
    })
    session.captured = True
    session.updated = time.monotonic()
    done = len(session.takes)
    if done >= _total():
        return f"That was the last one. All {done} takes are saved for {session.person}. Thanks!"
    return f"Got it. That's {done} of {_total()}."


async def _save_take(session: RetrainSession, ctx: dict[str, Any], style: str, pcm: bytes) -> None:
    try:
        settings = voice_pipeline.current_settings()
    except HubError as exc:
        raise RetrainError(503, str(exc)) from exc
    if not settings.internal_secret or not settings.jarvis_url:
        raise RetrainError(503, "the wake-voice store is not configured (gateway URL or internal secret)")
    limit = int(MAX_TAKE_SECONDS * voice_pipeline.BYTES_PER_S)
    if len(pcm) > limit:
        pcm = pcm[:limit - (limit % 2)]
    wav = voice_pipeline._wav_bytes(pcm)
    body = {
        "person": session.person,
        "style": style,
        "audio_b64": base64.b64encode(wav).decode("ascii"),
        "room": ctx.get("area") or "",
        "device": ctx.get("device_name") or "",
        "satellite": session.voice_name,
        "session_id": session.id,
    }
    headers = {"X-Internal-Secret": settings.internal_secret}
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as http, http.post(
            f"{settings.jarvis_url}/internal/wake-voice/retrain-clip", json=body, headers=headers
        ) as resp:
            if resp.status != 200:
                raise RetrainError(502, f"the wake-voice store refused the take (HTTP {resp.status})")
    except (aiohttp.ClientError, OSError, ValueError) as exc:
        raise RetrainError(502, f"the gateway could not be reached: {type(exc).__name__}") from exc
    log.info("wake retrain %s saved %s take %s for %s", session.id, style, len(session.takes) + 1, session.person)


def _outcome_reason(outcome: str) -> str:
    if outcome == "timeout":
        return "the take took too long"
    if outcome == "aborted":
        return "the take was stopped"
    if outcome == "cancelled":
        return "the take was interrupted"
    if outcome == "error":
        return "the voice pipeline failed"
    return f"the take ended unexpectedly ({outcome or 'no run'})"


def _is_cancel(text: str) -> bool:
    said = (text or "").strip().lower().strip(".,!? ")
    return said in _CANCEL_WORDS or said.startswith(("stop ", "stop!", "cancel ", "never mind", "forget it", "quit"))


def _prompt_for(session: RetrainSession, done: int) -> str:
    style = STYLES[session.style_index] if session.style_index < len(STYLES) else STYLES[-1]
    task = _STYLE_TASKS.get(style, "Say: Hey Jarvis.")
    if done == 0:
        return f"Let's record your wake word. {_total()} quick takes. {task}"
    lead = f"That's {done} of {_total()}."
    if session.take_in_style == 0:
        return f"{lead} {task}"
    return f"{lead} Once more: {task}"


def cancel(hub: Any, satellite: str, by: str = "") -> dict[str, Any] | None:
    """Cancel a capturing session (idempotent)."""
    session = _sessions.get(satellite)
    if session is None or session.state != "capturing":
        return session.public() if session is not None else None
    _finish_session(session, "cancelled", "cancelled from the settings page")
    task = session.task
    if task is not None and not task.done():
        task.cancel()
    try:
        voice = _voice_for(hub, satellite)
    except RetrainError:
        voice = None
    if voice is not None:
        pending = getattr(voice, "_pending", None)
        extra = pending[1] if isinstance(pending, tuple) and len(pending) == 2 and isinstance(pending[1], dict) else {}
        if extra.get("retrain_session") == session.id:
            voice._pending = None
        run = getattr(voice, "_run", None)
        if run is not None and getattr(run, "retrain", False):
            try:
                voice._cancel_run("the retraining session was cancelled")
            except Exception:
                log.debug("wake retrain %s: cancel_run failed", session.id, exc_info=True)
    log.info("wake retrain %s cancelled on %s by %s", session.id, session.voice_name, by or "admin")
    return session.public()


__all__ = [
    "RetrainError",
    "RetrainSession",
    "cancel",
    "claim_run",
    "eligible",
    "observe",
    "run_finished",
    "sessions",
    "start",
    "status_for",
]
