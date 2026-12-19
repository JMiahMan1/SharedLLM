"""Wake-word recordings: the household's own training audio, kept on its server.

Why the gateway owns this store:

* it already receives voice audio (``/api/voice/listen``, ``/api/stt/transcribe``);
* it already has the persistent ``./data`` volume (private chats, the trainer,
  MDM files), and the admin/parent routes and account-deletion fan-out live
  here;
* the family's satellites (HomeHub) forward opted-in turns here, so recordings
  made in the browser and turns kept from phones/satellites share one store,
  one retention policy and one purge path.

Privacy is the point of this module. Clips are children's voices and never
leave the household server: no online model, no RAG/memory index, no log line
with audio or a transcript, no feed or notification. Only admins and parents
(listed ``father``/``mother``) may list, play, download or delete them. The
opt-in switch itself lives in identity (``services/identity/wake_voice.py``).

Layout (``WAKE_VOICE_DIR``, default ``/app/data/wake_voice``)::

    <person>/<label>/<style>/<timestamp>.wav
    <person>/<label>/<style>/<timestamp>.json   (the sidecar)

``label`` is ``positive`` or ``negative``. Recorder positives use the styles
``normal``, ``quiet``, ``excited``, ``far`` and ``natural``; household noise
uses ``negative/household`` under the person ``household``. Kept phone turns
are ``positive_phone`` or ``negative_speech``; satellite turns are
``negative_speech``.
"""
from __future__ import annotations

import asyncio
import base64
import contextlib
import io
import json
import logging
import os
import re
import secrets
import shutil
import subprocess
import tarfile
import tempfile
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote

import aiohttp
from fastapi import APIRouter, Body, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse

from services.common import voice_speaker
from services.common.secrets import secret_matches
from services.gateway.config import IDENTITY_SVC, INTERNAL_SECRET

log = logging.getLogger("gateway.wake_voice")

SAMPLE_RATE = 16000
SAMPLE_WIDTH = 2
CHANNELS = 1
#: Positives recorded through the guided page: 20 + 10 + 10 + 10 + 10.
POSITIVE_STYLES = ("normal", "quiet", "excited", "far", "natural")
STYLE_TARGETS = {"normal": 20, "quiet": 10, "excited": 10, "far": 10, "natural": 10}
HOUSEHOLD_STYLE = "household"
PHONE_POSITIVE = "positive_phone"
NEGATIVE_SPEECH = "negative_speech"
#: Household takes are split into 2 s negatives on the server.
HOUSEHOLD_CLIP_SECONDS = 2.0
MAX_CLIP_BYTES = 512 * 1024
MAX_HOUSEHOLD_BYTES = 20 * 1024 * 1024
#: The guided page records 2.5 s; ten seconds still leaves room for a slow speaker.
MAX_CLIP_SECONDS = 10.0
#: A whole voice turn (the phone and the hub both cap a command at about 15 s).
MAX_TURN_SECONDS = 15.0
RETENTION_DAYS = 30
MAX_CLIPS_PER_PERSON = 500
RETENTION_INTERVAL_S = 3600.0
_SPEAKER_REARM_S = 10

_PERSON = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,63}$")
_LABELS = ("positive", "negative")

router = APIRouter()


# -- storage -----------------------------------------------------------------


def root() -> Path:
    return Path(os.getenv("WAKE_VOICE_DIR", "/app/data/wake_voice"))


#: Why the clips folder cannot be written, or "" when it can. Checked once at
#: startup: the folder is a bind mount, and Docker creates a missing one as
#: root, so the gateway (PUID) could not record a single clip.
_storage_error = ""


def check_storage() -> str:
    """Create the clips folder and prove it is writable; returns "" when it is.

    On a host that has never deployed, Docker creates the bind-mount folder as
    root while the gateway runs as PUID, so every recording failed with
    "Permission denied". Startup calls this once so the log names the reason,
    and the write routes answer 503 instead of failing per request.
    """
    global _storage_error
    folder = root()
    try:
        folder.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=folder, prefix=".writable-", suffix=".tmp"):
            pass
    except OSError:
        _storage_error = (
            f"wake-voice clips folder {folder} is not writable by uid {os.getuid()}; "
            "recordings are disabled"
        )
        log.error("[wake-voice] %s", _storage_error)
    else:
        _storage_error = ""
    return _storage_error


def storage_error() -> str:
    """The startup check's message, or "" when the folder is writable."""
    return _storage_error


def _require_storage() -> None:
    if _storage_error:
        raise HTTPException(status_code=503, detail=_storage_error)


def _safe_person(person: str) -> str:
    name = (person or "").strip().lower()
    if not _PERSON.match(name):
        raise HTTPException(status_code=422, detail="Pick a person first")
    return name


def _safe_style(style: str) -> str:
    name = (style or "").strip().lower()
    if name not in POSITIVE_STYLES and name not in (HOUSEHOLD_STYLE, PHONE_POSITIVE, NEGATIVE_SPEECH):
        raise HTTPException(status_code=422, detail="Unknown recording style")
    return name


def _safe_name(name: str) -> str:
    clean = Path(name or "").name
    if clean != name or not clean.endswith(".wav") or clean.startswith("."):
        raise HTTPException(status_code=404, detail="No such clip")
    return clean


def _label_for(style: str) -> str:
    return "positive" if style in POSITIVE_STYLES or style == PHONE_POSITIVE else "negative"


def _clip_dir(person: str, label: str, style: str) -> Path:
    return root() / person / label / style


def _stamp(now: datetime | None = None) -> str:
    return (now or datetime.now(UTC)).strftime("%Y%m%dT%H%M%S%fZ") + secrets.token_hex(3)


def wav_pcm(data: bytes) -> bytes:
    """The PCM payload of a 16 kHz mono 16-bit RIFF/WAVE file, or ValueError.

    Strict on purpose: a phone's WebM/Opus (or anything else) is converted
    before it gets here, so a file that is not already the household's one
    training format is refused rather than guessed at.
    """
    if len(data) < 44 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise ValueError("not a RIFF/WAVE file")
    pos = 12
    fmt: bytes | None = None
    payload: bytes | None = None
    while pos + 8 <= len(data):
        chunk = data[pos:pos + 4]
        size = int.from_bytes(data[pos + 4:pos + 8], "little")
        body = data[pos + 8:pos + 8 + size]
        if len(body) != size:
            raise ValueError("truncated WAVE chunk")
        if chunk == b"fmt ":
            fmt = body
        elif chunk == b"data":
            payload = body
        pos += 8 + size + (size & 1)
    if fmt is None or len(fmt) < 16 or payload is None:
        raise ValueError("WAVE has no fmt/data chunk")
    audio_format, channels, rate = (
        int.from_bytes(fmt[0:2], "little"),
        int.from_bytes(fmt[2:4], "little"),
        int.from_bytes(fmt[4:8], "little"),
    )
    bits = int.from_bytes(fmt[14:16], "little")
    if (audio_format, channels, rate, bits) != (1, CHANNELS, SAMPLE_RATE, SAMPLE_WIDTH * 8):
        raise ValueError("WAVE must be 16 kHz mono 16-bit PCM")
    if not payload or len(payload) % SAMPLE_WIDTH:
        raise ValueError("WAVE has no audio")
    return payload


def wrap_wav(pcm: bytes) -> bytes:
    """A 16 kHz mono 16-bit PCM payload as a RIFF/WAVE file."""
    header = b"RIFF" + (36 + len(pcm)).to_bytes(4, "little") + b"WAVE"
    header += b"fmt " + (16).to_bytes(4, "little")
    header += (1).to_bytes(2, "little") + CHANNELS.to_bytes(2, "little")
    header += SAMPLE_RATE.to_bytes(4, "little")
    header += (SAMPLE_RATE * CHANNELS * SAMPLE_WIDTH).to_bytes(4, "little")
    header += (CHANNELS * SAMPLE_WIDTH).to_bytes(2, "little") + (SAMPLE_WIDTH * 8).to_bytes(2, "little")
    header += b"data" + len(pcm).to_bytes(4, "little")
    return header + pcm


def _write(person: str, style: str, pcm: bytes, meta: dict[str, Any]) -> dict:
    label = _label_for(style)
    folder = _clip_dir(person, label, style)
    folder.mkdir(parents=True, exist_ok=True)
    stamp = _stamp()
    wav = folder / f"{stamp}.wav"
    sidecar = folder / f"{stamp}.json"
    created = datetime.now(UTC).isoformat()
    record = {
        "person": person,
        "label": label,
        "style": style,
        "room": str(meta.get("room") or "")[:120],
        "device": str(meta.get("device") or "")[:120],
        "source": str(meta.get("source") or "recorder")[:40],
        "created_at": created,
        "seconds": round(len(pcm) / (SAMPLE_RATE * SAMPLE_WIDTH), 2),
    }
    for key in ("transcript", "speaker", "confidence"):
        value = meta.get(key)
        if value not in (None, ""):
            record[key] = value if key != "transcript" else str(value)[:2000]
    wav.write_bytes(wrap_wav(pcm))
    sidecar.write_text(json.dumps(record, ensure_ascii=False, sort_keys=True), encoding="utf-8")
    _prune_person(person)
    return _clip_view(record, wav)


def _clip_view(record: dict, path: Path) -> dict:
    return {
        **record,
        "filename": path.name,
        "bytes": path.stat().st_size if path.exists() else 0,
        "url": f"/api/wake-voice/clips/{quote(str(record['person']))}/{quote(str(record['label']))}/"
               f"{quote(str(record['style']))}/{quote(path.name)}",
    }


def _sidecar_for(wav: Path) -> dict:
    try:
        found = json.loads(wav.with_suffix(".json").read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        found = {}
    return found if isinstance(found, dict) else {}


def _clip_created(wav: Path, record: dict) -> str:
    value = record.get("created_at")
    if isinstance(value, str) and value:
        return value
    return datetime.fromtimestamp(wav.stat().st_mtime, UTC).isoformat()


def clips(person: str | None = None, style: str | None = None) -> list[dict]:
    """Every stored clip (optionally for one person/style), newest first."""
    base = root()
    if not base.exists():
        return []
    people = [_safe_person(person)] if person else sorted(
        p.name for p in base.iterdir() if p.is_dir() and _PERSON.match(p.name)
    )
    found: list[dict] = []
    for name in people:
        for wav in (base / name).rglob("*.wav"):
            if style and wav.parent.name != style:
                continue
            if not wav.is_file():
                continue
            record = _sidecar_for(wav)
            record.setdefault("person", name)
            record.setdefault("label", wav.parent.parent.name)
            record.setdefault("style", wav.parent.name)
            record["created_at"] = _clip_created(wav, record)
            found.append(_clip_view(record, wav))
    found.sort(key=lambda item: (item.get("created_at") or "", item.get("filename") or ""), reverse=True)
    return found


def summary() -> dict:
    """Counts per person and style, with the recorder's targets."""
    counts: dict[str, dict[str, int]] = {}
    seconds: dict[str, float] = {}
    for clip in clips():
        person = str(clip.get("person") or "")
        style = str(clip.get("style") or "")
        counts.setdefault(person, {})[style] = counts.setdefault(person, {}).get(style, 0) + 1
        seconds[person] = seconds.get(person, 0.0) + float(clip.get("seconds") or 0.0)
    return {
        "counts": counts,
        "seconds": {name: round(value, 1) for name, value in seconds.items()},
        "targets": {**STYLE_TARGETS, "household_seconds": 150},
        "retention_days": RETENTION_DAYS,
        "max_clips_per_person": MAX_CLIPS_PER_PERSON,
    }


def delete_clip(person: str, label: str, style: str, filename: str) -> bool:
    if label not in _LABELS:
        raise HTTPException(status_code=404, detail="No such clip")
    name = _safe_name(filename)
    wav = _clip_dir(_safe_person(person), label, _safe_style(style)) / name
    if not wav.is_file():
        return False
    wav.unlink(missing_ok=True)
    wav.with_suffix(".json").unlink(missing_ok=True)
    return True


def delete_all(person: str) -> int:
    folder = root() / _safe_person(person)
    if not folder.is_dir():
        return 0
    removed = sum(1 for _ in folder.rglob("*.wav"))
    shutil.rmtree(folder, ignore_errors=True)
    return removed


def _prune_person(person: str) -> None:
    """Keep at most 30 days and 500 clips, oldest first."""
    folder = root() / person
    if not folder.is_dir():
        return
    wavs = sorted(
        (p for p in folder.rglob("*.wav") if p.is_file()),
        key=lambda p: _clip_created(p, _sidecar_for(p)),
        reverse=True,
    )
    cutoff = datetime.now(UTC) - timedelta(days=RETENTION_DAYS)
    for index, wav in enumerate(wavs):
        created = _clip_created(wav, _sidecar_for(wav))
        try:
            old = datetime.fromisoformat(created) < cutoff
        except (ValueError, TypeError):
            old = False
        if index >= MAX_CLIPS_PER_PERSON or old:
            wav.unlink(missing_ok=True)
            wav.with_suffix(".json").unlink(missing_ok=True)


def prune_all() -> int:
    base = root()
    if not base.exists():
        return 0
    removed = 0
    for folder in sorted(p for p in base.iterdir() if p.is_dir() and _PERSON.match(p.name)):
        before = sum(1 for _ in folder.rglob("*.wav"))
        _prune_person(folder.name)
        after = sum(1 for _ in folder.rglob("*.wav"))
        removed += max(0, before - after)
    return removed


async def run_retention_loop(interval: float = RETENTION_INTERVAL_S) -> None:
    """Hourly retention sweep, alongside the gateway's other background loops."""
    while True:
        try:
            removed = await asyncio.to_thread(prune_all)
            if removed:
                log.info("[wake-voice] retention removed %d old clips", removed)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # never let retention take the process down
            log.warning("[wake-voice] retention sweep failed: %s", exc)
        await asyncio.sleep(interval)


# -- conversion and opt-in ---------------------------------------------------


def _ffmpeg_wav(data: bytes) -> bytes | None:
    """Decode whatever the phone recorded (WebM/Opus, m4a) to 16 kHz mono WAV."""
    try:
        done = subprocess.run(
            [
                "ffmpeg", "-hide_banner", "-loglevel", "error", "-i", "pipe:0",
                "-ac", str(CHANNELS), "-ar", str(SAMPLE_RATE), "-sample_fmt", "s16",
                "-f", "wav", "pipe:1",
            ],
            input=data, capture_output=True, timeout=30, check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        log.warning("[wake-voice] could not run ffmpeg (%s); the turn was not kept", type(exc).__name__)
        return None
    if done.returncode != 0 or not done.stdout:
        log.warning("[wake-voice] ffmpeg could not read a %d-byte turn; it was not kept", len(data))
        return None
    try:
        return wrap_wav(wav_pcm(done.stdout))
    except ValueError:
        log.warning("[wake-voice] ffmpeg produced no usable WAV; the turn was not kept")
        return None


async def normalise_wav(data: bytes) -> bytes | None:
    """A valid household WAV, converting only when the input is not one already."""
    try:
        return wrap_wav(wav_pcm(data))
    except ValueError:
        return await asyncio.to_thread(_ffmpeg_wav, data)


async def identity_opt_in(username: str) -> bool:
    """Ask identity (the owner of the switch) whether this person opted in."""
    name = (username or "").strip().lower()
    if not name:
        return False
    headers = {"X-Internal-Secret": str(INTERNAL_SECRET or "")}
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=3)) as client, client.get(
            f"{IDENTITY_SVC}/api/internal/wake-voice/{quote(name)}", headers=headers
        ) as resp:
            if resp.status != 200:
                return False
            body = await resp.json(content_type=None)
    except Exception as exc:  # a down identity means "not opted in", never a kept clip
        log.warning("[wake-voice] opt-in lookup failed (%s); the turn was not kept", type(exc).__name__)
        return False
    return bool(isinstance(body, dict) and body.get("enabled") is True)


def _peek_speaker_record(text: str) -> dict | None:
    """The Voice ID record for this transcript, re-armed for the chat request.

    The speech-to-text proxy stores the speaker under the transcript for 20 s
    and the chat handler consumes it. The hub forwards the turn here first, so
    this reads it once and puts it back briefly: whichever arrives first, the
    chat request still gets its speaker, and the record still expires.
    """
    from services.gateway.cache import get_redis

    key = voice_speaker.key(text)
    if not key:
        return None
    try:
        store = get_redis()
        raw = store.getdel(key)
        if raw is None:
            return None
        with contextlib.suppress(Exception):
            store.set(key, raw, ex=_SPEAKER_REARM_S)
    except Exception:
        return None
    return voice_speaker.decode_record(raw)


async def capture_phone_turn(username: str, audio: bytes, mime: str, transcript: str, device: str = "phone") -> None:
    """Keep one phone turn for a person who opted in (best effort, never blocks the reply)."""
    if _storage_error:
        return
    if not _PERSON.match((username or "").strip().lower()) or not transcript or not audio:
        return
    if not await identity_opt_in(username):
        return
    wav = await normalise_wav(audio)
    if wav is None:
        return
    try:
        pcm = wav_pcm(wav)
    except ValueError:
        return
    if len(pcm) > MAX_CLIP_BYTES or len(pcm) / (SAMPLE_RATE * SAMPLE_WIDTH) > MAX_TURN_SECONDS:
        log.info("[wake-voice] a phone turn for %s was too long to keep", username)
        return
    words = voice_speaker.normalize(transcript)
    style = PHONE_POSITIVE if words.startswith("hey jarvis") else NEGATIVE_SPEECH
    await asyncio.to_thread(
        _write, username.lower(), style, pcm,
        {"source": "phone", "device": device, "transcript": transcript, "speaker": username},
    )
    log.info("[wake-voice] kept one phone turn for %s (%d bytes)", username, len(pcm))


async def capture_satellite_turn(source: str, transcript: str, audio: bytes, room: str = "") -> bool:
    """Keep one satellite turn only for an opted-in, confidently identified speaker."""
    if _storage_error:
        return False
    if not transcript or not audio:
        return False
    record = await asyncio.to_thread(_peek_speaker_record, transcript)
    speaker = record.get("username") if record else None
    if not speaker or not _PERSON.match(speaker.strip().lower()):
        return False
    if not await identity_opt_in(speaker):
        return False
    wav = await normalise_wav(audio)
    if wav is None:
        return False
    try:
        pcm = wav_pcm(wav)
    except ValueError:
        return False
    if len(pcm) > MAX_CLIP_BYTES or len(pcm) / (SAMPLE_RATE * SAMPLE_WIDTH) > MAX_TURN_SECONDS:
        return False
    await asyncio.to_thread(
        _write, speaker.lower(), NEGATIVE_SPEECH, pcm,
        {
            "source": source or "satellite",
            "device": source or "satellite",
            "room": room,
            "transcript": transcript,
            "speaker": speaker,
            "confidence": record.get("score"),
        },
    )
    log.info("[wake-voice] kept one satellite turn for %s (%d bytes)", speaker, len(pcm))
    return True


# -- auth --------------------------------------------------------------------


async def _require_recorder(request: Request) -> dict:
    """Admins and parents (the same people who manage a child's settings)."""
    from services.gateway.main import _acting_identity

    ident = await _acting_identity(request)
    if not ident:
        raise HTTPException(status_code=401, detail="Sign in first")
    if not (ident.get("is_admin") or ident.get("family_role") in ("father", "mother")):
        raise HTTPException(status_code=403, detail="Only a parent or an admin can manage these recordings")
    return ident


def _require_internal(request: Request) -> None:
    if not secret_matches(request.headers.get("X-Internal-Secret"), INTERNAL_SECRET):
        raise HTTPException(status_code=403, detail="Internal only")


# -- recorder routes ---------------------------------------------------------


@router.get("/api/wake-voice/summary")
async def get_summary(request: Request):
    await _require_recorder(request)
    return await asyncio.to_thread(summary)


@router.get("/api/wake-voice/clips")
async def get_clips(request: Request, person: str | None = None, style: str | None = None):
    await _require_recorder(request)
    return {"clips": await asyncio.to_thread(clips, person, style)}


@router.get("/api/wake-voice/clips/{person}/{label}/{style}/{filename}")
async def get_clip(request: Request, person: str, label: str, style: str, filename: str):
    await _require_recorder(request)
    if label not in _LABELS:
        raise HTTPException(status_code=404, detail="No such clip")
    path = _clip_dir(_safe_person(person), label, _safe_style(style)) / _safe_name(filename)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="No such clip")
    return FileResponse(path, media_type="audio/wav")


@router.delete("/api/wake-voice/clips/{person}/{label}/{style}/{filename}")
async def remove_clip(request: Request, person: str, label: str, style: str, filename: str):
    await _require_recorder(request)
    removed = await asyncio.to_thread(delete_clip, person, label, style, filename)
    if not removed:
        raise HTTPException(status_code=404, detail="No such clip")
    return {"status": "SUCCESS"}


@router.delete("/api/wake-voice/people/{person}")
async def remove_person(request: Request, person: str):
    await _require_recorder(request)
    removed = await asyncio.to_thread(delete_all, person)
    return {"status": "SUCCESS", "removed": removed}


@router.post("/api/wake-voice/recordings")
async def add_recording(request: Request, body: dict = Body(...)):
    """One guided take (2.5 s) or a longer household take, split into 2 s clips."""
    await _require_recorder(request)
    _require_storage()
    person = _safe_person(str(body.get("person") or ""))
    style = _safe_style(str(body.get("style") or ""))
    raw = str(body.get("audio_b64") or "").strip()
    if not raw:
        raise HTTPException(status_code=400, detail="A recording is required.")
    try:
        data = base64.b64decode(raw, validate=True)
    except Exception:
        raise HTTPException(status_code=400, detail="That is not a recording.") from None
    if not data:
        raise HTTPException(status_code=400, detail="That recording is empty.")
    limit = MAX_HOUSEHOLD_BYTES if style == HOUSEHOLD_STYLE else MAX_CLIP_BYTES
    if len(data) > limit:
        raise HTTPException(status_code=413, detail="That recording is too long.")
    try:
        pcm = wav_pcm(data)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Recordings must be 16 kHz mono 16-bit WAV.") from exc
    if style != HOUSEHOLD_STYLE and len(pcm) / (SAMPLE_RATE * SAMPLE_WIDTH) > MAX_CLIP_SECONDS:
        raise HTTPException(status_code=422, detail="A guided recording must be ten seconds or less.")
    meta = {
        "room": str(body.get("room") or ""),
        "device": str(body.get("device") or ""),
        "source": "recorder",
    }
    if style == HOUSEHOLD_STYLE:
        step = int(HOUSEHOLD_CLIP_SECONDS * SAMPLE_RATE) * SAMPLE_WIDTH
        pieces = [pcm[i:i + step] for i in range(0, len(pcm), step) if pcm[i:i + step]]
        kept = await asyncio.to_thread(
            lambda: [_write("household", HOUSEHOLD_STYLE, piece, {**meta, "source": "recorder"}) for piece in pieces]
        )
        return {"status": "SUCCESS", "clips": kept}
    clip = await asyncio.to_thread(_write, person, style, pcm, meta)
    return {"status": "SUCCESS", "clip": clip}


# -- guided retraining session (parent/admin -> HomeHub) ---------------------

_RETRAIN_SAT = re.compile(r"^[A-Za-z0-9_.:-]{1,200}$")


def _retrain_satellite(body: dict[str, Any]) -> str:
    sat = str((body or {}).get("satellite") or "").strip()
    if not sat:
        raise HTTPException(status_code=422, detail="Pick a satellite first")
    if not _RETRAIN_SAT.match(sat):
        raise HTTPException(status_code=422, detail="That satellite id is not valid")
    return sat


@router.get("/api/wake-voice/retrain/satellites")
async def retrain_satellites(request: Request):
    """Eligible voice satellites and any session status (parent/admin)."""
    await _require_recorder(request)
    from services.gateway.automation_routes import _answer, _hub

    status, body = await _hub("GET", "/hub/wake_retrain/satellites", request=request)
    return _answer(status, body)


@router.post("/api/wake-voice/retrain/start")
async def retrain_start(request: Request, body: dict = Body(...)):
    """Start a guided wake-word retraining session on a satellite."""
    ident = await _require_recorder(request)
    from services.gateway.automation_routes import _answer, _hub

    person = _safe_person(str((body or {}).get("person") or ""))
    satellite = _retrain_satellite(body)
    status, payload = await _hub(
        "POST",
        "/hub/wake_retrain/start",
        json={"satellite": satellite, "person": person, "requested_by": str(ident.get("user") or "")},
        request=request,
    )
    return _answer(status, payload)


@router.get("/api/wake-voice/retrain/session")
async def retrain_session(request: Request, satellite: str = ""):
    """Status of one satellite's retraining session (parent/admin)."""
    await _require_recorder(request)
    from services.gateway.automation_routes import _answer, _hub

    sat = (satellite or "").strip()
    if not sat or not _RETRAIN_SAT.match(sat):
        raise HTTPException(status_code=422, detail="A satellite is required")
    status, body = await _hub("GET", "/hub/wake_retrain/session", params={"satellite": sat}, request=request)
    return _answer(status, body)


@router.post("/api/wake-voice/retrain/cancel")
async def retrain_cancel(request: Request, body: dict = Body(...)):
    """Cancel a capturing retraining session (parent/admin)."""
    await _require_recorder(request)
    from services.gateway.automation_routes import _answer, _hub

    satellite = _retrain_satellite(body)
    status, payload = await _hub("POST", "/hub/wake_retrain/cancel", json={"satellite": satellite}, request=request)
    return _answer(status, payload)


# -- export for training -----------------------------------------------------


def _export_member(clip: dict) -> tuple[str, str]:
    """The archive directory and base name for a clip, in the trainer's layout."""
    person = str(clip.get("person") or "unknown")
    style = str(clip.get("style") or "")
    filename = str(clip.get("filename") or "clip.wav")
    if style in POSITIVE_STYLES:
        return f"hey_jarvis/{person}", filename
    if style == PHONE_POSITIVE:
        return "positive_phone", f"{person}-{filename}"
    return "negative_household", f"{person}-{filename}"


def build_export(people: list[str] | None = None) -> tempfile.SpooledTemporaryFile:
    """A tar.gz of the chosen people's WAVs + sidecars, with a manifest of counts."""
    wanted = {p.strip().lower() for p in (people or []) if p.strip()}
    tmp = tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024)  # noqa: SIM115 - returned; the route closes it
    manifest: dict[str, Any] = {
        "format": "jarvis-wake-voice",
        "version": 1,
        "created_at": datetime.now(UTC).isoformat(),
        "people": sorted(wanted) if wanted else "all",
        "counts": {},
    }
    with tarfile.open(fileobj=tmp, mode="w:gz") as tar:
        for clip in clips():
            person = str(clip.get("person") or "")
            if wanted and person not in wanted and person != "household":
                continue
            folder, base = _export_member(clip)
            source = root() / person / str(clip.get("label")) / str(clip.get("style")) / str(clip.get("filename"))
            if not source.is_file():
                continue
            tar.add(source, arcname=f"{folder}/{base}", recursive=False)
            sidecar = source.with_suffix(".json")
            if sidecar.is_file():
                tar.add(sidecar, arcname=f"{folder}/{base}.json", recursive=False)
            manifest["counts"][folder] = manifest["counts"].get(folder, 0) + 1
        payload = json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True).encode()
        info = tarfile.TarInfo("manifest.json")
        info.size = len(payload)
        info.mtime = int(datetime.now(UTC).timestamp())
        tar.addfile(info, io.BytesIO(payload))
    tmp.seek(0)
    return tmp


@router.get("/api/wake-voice/export")
async def export_for_training(request: Request, people: str = ""):
    """Admin-only tar for the household's own trainer (pulled over the LAN)."""
    from services.gateway.main import _require_admin

    await _require_admin(request)
    chosen = [part for part in people.split(",") if part.strip()]
    tmp = await asyncio.to_thread(build_export, chosen)

    def stream() -> Iterator[bytes]:
        try:
            while chunk := tmp.read(1024 * 1024):
                yield chunk
        finally:
            tmp.close()

    return StreamingResponse(
        stream(),
        media_type="application/gzip",
        headers={"Content-Disposition": 'attachment; filename="wake-voice.tar.gz"'},
    )


# -- internal: turns kept for opted-in people --------------------------------


@router.post("/internal/wake-voice/turn")
async def ingest_turn(request: Request, body: dict = Body(...)):
    """A satellite turn (forwarded by HomeHub after speech to text)."""
    _require_internal(request)
    _require_storage()
    transcript = str(body.get("transcript") or "").strip()
    raw = str(body.get("audio_b64") or "").strip()
    if not transcript or not raw:
        raise HTTPException(status_code=422, detail="transcript and audio_b64 are required")
    try:
        audio = base64.b64decode(raw, validate=True)
    except Exception:
        raise HTTPException(status_code=422, detail="audio_b64 is not base64") from None
    kept = await capture_satellite_turn(
        str(body.get("source") or body.get("satellite") or "satellite")[:120],
        transcript,
        audio,
        str(body.get("room") or "")[:120],
    )
    # Never echo the transcript or audio back: only whether a clip was kept.
    return JSONResponse({"stored": kept})


# -- purge and orphans -------------------------------------------------------


@router.post("/internal/wake-voice/retrain-clip")
async def ingest_retrain_clip(request: Request, body: dict = Body(...)):
    """A guided retraining take (HomeHub -> gateway): a positive clip for one person.

    Internal only. The raw audio stays on this server; no transcript is stored.
    """
    _require_internal(request)
    _require_storage()
    person = _safe_person(str((body or {}).get("person") or ""))
    style = _safe_style(str((body or {}).get("style") or ""))
    if style not in POSITIVE_STYLES:
        raise HTTPException(status_code=422, detail="Retraining saves wake-word takes only")
    raw = str((body or {}).get("audio_b64") or "").strip()
    if not raw:
        raise HTTPException(status_code=400, detail="A recording is required.")
    try:
        data = base64.b64decode(raw, validate=True)
    except Exception:
        raise HTTPException(status_code=400, detail="That is not a recording.") from None
    if not data:
        raise HTTPException(status_code=400, detail="That recording is empty.")
    if len(data) > MAX_CLIP_BYTES:
        raise HTTPException(status_code=413, detail="That recording is too long.")
    try:
        pcm = wav_pcm(data)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Recordings must be 16 kHz mono 16-bit WAV.") from exc
    seconds = len(pcm) / (SAMPLE_RATE * SAMPLE_WIDTH)
    if seconds > MAX_TURN_SECONDS:
        # Keep at most the guided-take cap; the utterance is already a wake phrase.
        limit = int(MAX_TURN_SECONDS * SAMPLE_RATE) * SAMPLE_WIDTH
        pcm = pcm[:limit]
    meta = {
        "room": str((body or {}).get("room") or ""),
        "device": str((body or {}).get("device") or ""),
        "source": "retrain",
    }
    clip = await asyncio.to_thread(_write, person, style, pcm, meta)
    return {"status": "SUCCESS", "clip": clip}


@router.post("/internal/users/{username}/purge")
async def purge_user(request: Request, username: str):
    _require_internal(request)
    removed = await asyncio.to_thread(delete_all, username)
    log.info("[wake-voice] purge removed %d clips for %s", removed, username)
    return {"service": "gateway", "username": username, "removed": removed}


@router.post("/internal/orphans")
async def orphan_sweep(request: Request, body: dict = Body(...)):
    """Usernames with clips that no longer exist, optionally deleted."""
    _require_internal(request)
    known = {str(name).strip().lower() for name in (body.get("usernames") or []) if str(name).strip()}
    base = root()
    found = sorted(
        p.name for p in (base.iterdir() if base.is_dir() else [])
        if p.is_dir() and _PERSON.match(p.name) and p.name not in known and p.name != "household"
    )
    if body.get("clean"):
        for name in found:
            await asyncio.to_thread(delete_all, name)
    return {"service": "gateway", "orphans": found, "cleaned": bool(body.get("clean"))}
