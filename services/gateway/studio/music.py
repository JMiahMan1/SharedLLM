"""The workspace as a music studio: write songs, change them, mix them.

A song takes minutes, longer than a browser or a tunnel keeps a request open.
So the model host gets an order, the order is written down in the workspace
(``assets/music-jobs.json``), and the finished song lands under ``assets/`` with
everything it was made from. Whoever looks next (a task here, the open page, the
model asking) brings it in: closing the page or restarting this service does
not lose a song.
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import re
import time
from collections.abc import Callable
from typing import Any

from services.gateway import workspace_api as ws
from services.gateway.studio import media, steps

log = logging.getLogger("gateway.studio.music")

JOBS_PATH = f"{media.ASSETS_DIR}/music-jobs.json"
ORDERS = "/api/audio/music/jobs"
LOOK_EVERY_S = 4.0
#: The queue is shared with everybody's songs and pictures, so waiting is normal.
WAIT_S = 45 * 60.0
ORDER_TIMEOUT_S = 90.0
MIX_TIMEOUT_S = 900.0
#: A failed or lost order stays listed this long, so that the person sees why.
FAILED_KEPT_S = 24 * 3600.0
SHEETS_DIR = "sheets"
#: What the music studio writes for ``sheets``, the pages to print first.
SHEET_FILES = ("chords.html", "sheet.html", "song.musicxml", "song.mid", "song.chordpro")
SOUNDS = (".wav", ".flac", ".mp3", ".m4a", ".ogg")

_locks: dict[str, asyncio.Lock] = {}
_followers: set[asyncio.Task] = set()


def _lock(workspace_id: str) -> asyncio.Lock:
    return _locks.setdefault(workspace_id, asyncio.Lock())


#: The voices take this much in one breath.
LINE_CHARS, SCRIPT_LINES = 900, 200
_SAID_BY = re.compile(r"^\s*\**([^\W\d_][\w .'-]{0,39}?)\**\s*(?:\(([^()]{1,120})\))?\s*:\**\s*(.*)$")


def script(text: str, voices: dict[str, str]) -> dict[str, Any]:
    """Lines ``Name: words`` (or ``Name (amused): words``) as an order for the voices.

    A line without a name goes on with whoever spoke last. Long passages are cut between sentences.
    """
    names = {name.strip().casefold(): name.strip() for name in voices if name.strip() and str(voices[name]).strip()}
    said: list[dict[str, str]] = []
    for number, raw in enumerate(text.splitlines(), 1):
        if not raw.strip():
            continue
        found = _SAID_BY.match(raw)
        who = names.get(found.group(1).strip().casefold()) if found else None
        if found and who:
            said.append({"speaker": who, "text": found.group(3).strip(), **({"how": found.group(2).strip()} if found.group(2) else {})})
        elif said:
            said[-1]["text"] = f"{said[-1]['text']} {raw.strip()}".strip()
        else:
            raise ValueError(f"line {number} does not begin with one of the names: {', '.join(names.values()) or 'none is described'}")
    lines = []
    for line in said:
        pieces = [""]
        for sentence in re.split(r"(?<=[.!?])\s+", line["text"]):
            while len(sentence) > LINE_CHARS:  # no sentence ends here: between two words
                cut = sentence.rfind(" ", 0, LINE_CHARS)
                pieces.append(sentence[:cut if cut > 0 else LINE_CHARS])
                sentence = sentence[len(pieces[-1]):].strip()
            if len(pieces[-1]) + len(sentence) < LINE_CHARS:
                pieces[-1] = f"{pieces[-1]} {sentence}".strip()
            else:
                pieces.append(sentence)
        lines += [{**line, "text": piece} for piece in pieces if piece]
    if not lines:
        raise ValueError("nobody says anything yet")
    if len(lines) > SCRIPT_LINES:
        raise ValueError(f"{len(lines)} passages are too many for one recording, at most {SCRIPT_LINES}; make it in two parts")
    speaking = {line["speaker"] for line in lines}
    return {"speakers": {names[key]: {"how": how.strip()} for key, how in ((n.strip().casefold(), str(h)) for n, h in voices.items())
                         if key in names and names[key] in speaking}, "lines": lines}


async def _change_jobs(
    workspace_id: str, user: str, change: Callable[[list[dict[str, Any]]], list[dict[str, Any]]]
) -> list[dict[str, Any]]:
    """Read the list of orders, change it, write it back unless someone else wrote in between."""
    for _attempt in range(media.MANIFEST_WRITE_ATTEMPTS):
        try:
            raw = await ws.read_text_exact(workspace_id, JOBS_PATH, user=user, max_bytes=media.MANIFEST_MAX_BYTES)
            sha = ws.sha256(raw)
        except ws.WorkspaceFileNotFound:
            raw, sha = "", ws.CREATE_ONLY
        try:
            jobs = json.loads(raw)["jobs"] if raw else []
        except (ValueError, KeyError, TypeError) as exc:
            raise media.MediaError(f"{JOBS_PATH} cannot be read: {exc}") from exc
        changed = change([dict(job) for job in jobs])
        if changed == jobs:
            return changed
        try:
            await ws.write_file(workspace_id, JOBS_PATH, json.dumps({"jobs": changed}, indent=2, ensure_ascii=False),
                                user=user, expected_sha256=sha)
            return changed
        except ws.WorkspaceConflict:
            continue
    raise media.MediaError(f"{JOBS_PATH} kept changing; try again")


async def _host(method: str, endpoint: str, payload: dict[str, Any], timeout: float) -> tuple[int, dict[str, Any]]:
    return await ws.request(endpoint, payload, timeout, method=method, base_url=media._studio_url(), internal=False)


async def _store(workspace_id: str, asset: media.Asset, data: bytes, user: str) -> media.Asset:
    """Write the sound under a name nothing has yet: a new take never replaces the one somebody liked."""
    first, dot, suffix = asset.path.rpartition(".")
    for number in range(1, 500):
        asset.path = f"{first}{f'-{number}' if number > 1 else ''}{dot}{suffix}"
        try:
            await ws.write_bytes(workspace_id, asset.path, data, user=user, expected_sha256=ws.CREATE_ONLY)
        except ws.WorkspaceConflict:
            continue
        asset.bytes = len(data)
        asset.made_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        await media._record(workspace_id, asset, user)
        await _keep_steps(workspace_id, asset, user)
        return asset
    raise media.MediaError(f"there are too many songs called {first}; choose another name")


async def how_it_was_made(workspace_id: str, path: str, user: str) -> str:
    """Every step to this sound or these sheets, from what the workspace keeps about them."""
    return steps.story(path, (await media.manifest(workspace_id, user=user))["assets"])


async def _keep_steps(workspace_id: str, asset: media.Asset, user: str) -> None:
    """The steps as a file next to the work. The work itself is saved already, so a fault here never loses it."""
    try:
        await ws.write_file(workspace_id, steps.note_path(asset.path, asset.kind),
                            await how_it_was_made(workspace_id, asset.path, user), user=user)
    except (ws.WorkspaceError, media.MediaError) as exc:
        log.warning("the steps of a finished work could not be written down: %s", exc)


async def order(
    workspace_id: str, request: dict[str, Any], *, name: str, user: str, source: str = "", wait: bool = False
) -> dict[str, Any]:
    """Order a song or a change of one; answers with the order, or with the finished song when ``wait``."""
    payload = dict(request)
    if source:
        payload["source_b64"] = base64.b64encode(await ws.read_bytes(workspace_id, source, user=user)).decode("ascii")
    status, body = await _host("POST", ORDERS, payload, ORDER_TIMEOUT_S)
    if not 200 <= status < 300 or not body.get("id"):
        raise media.MediaError(str(body.get("error") or f"the music studio answered HTTP {status}")[:300], status=status)
    sheets = request.get("change") == "sheets"
    path = media.asset_path(name, suffix="", folder=SHEETS_DIR) if sheets else media.asset_path(name, suffix=".wav")
    made = {"id": str(body["id"]), "status": "queued", "path": path, "request": request, "source": source,
            "ordered_at": time.time()}
    async with _lock(workspace_id):
        await _change_jobs(workspace_id, user, lambda jobs: [*jobs, made])
    task = asyncio.create_task(_follow(workspace_id, made["id"], user))
    _followers.add(task)
    task.add_done_callback(_followers.discard)
    if not wait:
        return {"ok": True, "job": made, "message": f"{'The sheet music' if sheets else 'The conversation' if request.get('talk') else 'The song'} is being made; it will be saved as {path}."}
    done = await asyncio.shield(task)
    if done is None or done.get("status") != "done":
        raise media.MediaError(str((done or {}).get("error") or "the song was not finished in time"))
    return {"ok": True, **done["asset"]}


async def _follow(workspace_id: str, job_id: str, user: str) -> dict[str, Any] | None:
    """Look after one order until it is in the workspace."""
    until = time.monotonic() + WAIT_S
    while time.monotonic() < until:
        await asyncio.sleep(LOOK_EVERY_S)
        try:
            job = await bring_in(workspace_id, job_id, user)
        except (media.MediaError, ws.WorkspaceError, OSError) as exc:
            log.warning("a song could not be looked after just now: %s", exc)
            continue
        if job is None or job["status"] in ("done", "error"):
            return job
    return None


async def bring_in(workspace_id: str, job_id: str, user: str) -> dict[str, Any] | None:
    """Where one order is. A finished song is saved first; ``None`` when there is no such order (any more)."""
    async with _lock(workspace_id):
        jobs = await _change_jobs(workspace_id, user, lambda jobs: jobs)
        job = next((one for one in jobs if one.get("id") == job_id), None)
        if job is None or job["status"] == "error":
            return job or _finished.get(job_id)
        status, body = await _host("GET", f"{ORDERS}/{job_id}", {}, ORDER_TIMEOUT_S)
        if status == 404:
            body = {"status": "error", "error": "the music studio was restarted and forgot this song; order it again"}
        elif not 200 <= status < 300:
            raise media.MediaError(f"the music studio answered HTTP {status}")
        if body.get("audio_b64") or body.get("files"):
            asset = await (_save_sheets if body.get("files") else _save)(workspace_id, job, body, user)
            await _change_jobs(workspace_id, user, lambda jobs: [one for one in jobs if one.get("id") != job_id])
            _finished[job_id] = {**job, "status": "done", "asset": asset.to_dict()}
            while len(_finished) > 200:
                _finished.pop(next(iter(_finished)))
            return _finished[job_id]
        state = "error" if body.get("status") in ("error", "cancelled") else str(body.get("status") or "queued")
        news = {"status": state, "position": body.get("position"),
                "section": (body.get("progress") or {}).get("section")}
        if state == "error":
            news["error"] = str(body.get("error") or "the song was cancelled")[:300]
            await _change_jobs(workspace_id, user,
                               lambda jobs: [{**one, **news} if one.get("id") == job_id else one for one in jobs])
        return {**job, **news}


#: Orders that ended, for whoever still asks after them.
_finished: dict[str, dict[str, Any]] = {}


async def _save(workspace_id: str, job: dict[str, Any], body: dict[str, Any], user: str) -> media.Asset:
    meta = body.get("meta") if isinstance(body.get("meta"), dict) else {}
    request = job["request"]
    if request.get("talk"):
        talk = request["talk"]
        asset = media.Asset(kind="audio", path=job["path"], prompt=f"conversation of {', '.join(talk['speakers'])}", model=str(meta.get("model") or ""), details={
            "duration_s": meta.get("duration_s"), "voices": {name: voice["how"] for name, voice in talk["speakers"].items()}, "lines": meta.get("lines"),
            "lyrics": "\n".join(f"{line['speaker']}{' (' + line['how'] + ')' if line.get('how') else ''}: {line['text']}" for line in talk["lines"])})
        return await _store(workspace_id, asset, media._decoded(body["audio_b64"], "conversation"), user)
    details = {name: meta.get(name) for name in ("duration_s", "bpm", "key", "seed", "lyrics", "track") if meta.get(name)}
    details.update({name: value for name, value in request.items() if value is not None and name != "duration_s"})
    if meta.get("seed") is not None:
        details["seed"] = meta["seed"]
    if job.get("source"):
        details["source"] = job["source"]
    asset = media.Asset(kind="audio", path=job["path"], prompt=str(request.get("prompt") or ""),
                        model=str(meta.get("model") or ""), details=details)
    return await _store(workspace_id, asset, media._decoded(body["audio_b64"], "music"), user)


async def _save_sheets(workspace_id: str, job: dict[str, Any], body: dict[str, Any], user: str) -> media.Asset:
    """Every page and file in a folder of its own, one that nothing has yet."""
    files = {name: media._decoded(body["files"].get(name), name) for name in SHEET_FILES}
    meta = body.get("meta") if isinstance(body.get("meta"), dict) else {}
    details = {**(meta.get("report") or {}), "source": job.get("source"), "files": list(SHEET_FILES)}
    for number in range(1, 500):
        folder = f"{job['path']}{f'-{number}' if number > 1 else ''}"
        first, *others = SHEET_FILES
        try:
            await ws.write_bytes(workspace_id, f"{folder}/{first}", files[first], user=user, expected_sha256=ws.CREATE_ONLY)
        except ws.WorkspaceConflict:
            continue
        for name in others:
            await ws.write_bytes(workspace_id, f"{folder}/{name}", files[name], user=user)
        asset = media.Asset(kind="sheets", path=folder, prompt=str(job["request"].get("title") or ""), model="music_sheets",
                            bytes=sum(map(len, files.values())), details=details,
                            made_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
        await media._record(workspace_id, asset, user)
        await _keep_steps(workspace_id, asset, user)
        return asset
    raise media.MediaError(f"there are too many sheets called {job['path']}; choose another name")


async def songs(workspace_id: str, user: str) -> dict[str, Any]:
    """Every sound of this workspace, newest first, and the songs that are still being made."""
    now = time.time()
    async with _lock(workspace_id):
        jobs = await _change_jobs(workspace_id, user, lambda jobs: [
            job for job in jobs
            if job.get("status") != "error" or now - float(job.get("ordered_at") or 0) < FAILED_KEPT_S])
    seen = await asyncio.gather(*(bring_in(workspace_id, str(job["id"]), user) for job in jobs), return_exceptions=True)
    making = []
    for job, state in zip(jobs, seen, strict=True):
        if isinstance(state, (media.MediaError, ws.WorkspaceError, OSError)):
            making.append({**job, "note": "the music studio does not answer right now"})
        elif isinstance(state, BaseException):
            raise state
        elif state is not None and state["status"] != "done":
            making.append(state)
    known = await media.manifest(workspace_id, user=user)
    told = {str(item.get("path")): item for item in known["assets"] if isinstance(item, dict)}
    files = await ws.list_files(workspace_id, user=user, recursive=True, max_depth=4, max_entries=2000)
    # The files are what counts: one that was added by hand is a sound too, one that was deleted is gone.
    sounds = [
        told.get(str(entry.get("path"))) or {"kind": "audio", "path": str(entry.get("path")), "bytes": entry.get("size") or 0}
        for entry in files if str(entry.get("path")).lower().endswith(SOUNDS)]
    sounds.sort(key=lambda item: str(item.get("made_at") or ""), reverse=True)
    there = {str(entry.get("path")) for entry in files}
    sheets = [item for item in told.values() if item.get("kind") == "sheets" and f"{item['path']}/{SHEET_FILES[0]}" in there]
    sheets.sort(key=lambda item: str(item.get("made_at") or ""), reverse=True)
    return {"songs": sounds, "sheets": sheets, "making": making}


async def forget(workspace_id: str, job_id: str, user: str) -> dict[str, Any]:
    """Take back an order that still waits, or put away one that failed."""
    async with _lock(workspace_id):
        jobs = await _change_jobs(workspace_id, user, lambda jobs: jobs)
        job = next((one for one in jobs if one.get("id") == job_id), None)
        if job is None:
            raise ws.WorkspaceFileNotFound("no such song is being made", 404)
        if job["status"] != "error":
            status, body = await _host("DELETE", f"{ORDERS}/{job_id}", {}, ORDER_TIMEOUT_S)
            if status not in (200, 404):
                raise ws.WorkspaceConflict(str(body.get("error") or "the song is being made and cannot be stopped"), 409)
        await _change_jobs(workspace_id, user, lambda jobs: [one for one in jobs if one.get("id") != job_id])
    return {"ok": True}


async def mix(
    workspace_id: str, tracks: list[dict[str, Any]], *, name: str, kind: str, lufs: float | None, user: str
) -> dict[str, Any]:
    """Several sounds of the workspace become one file."""
    sounds: dict[str, str] = {}
    for path in dict.fromkeys(str(track["path"]) for track in tracks):
        sounds[path] = base64.b64encode(await ws.read_bytes(workspace_id, path, user=user)).decode("ascii")
    order_ = {"format": kind, "tracks": [
        {**{key: value for key, value in track.items() if key != "path"}, "audio_b64": sounds[track["path"]]}
        for track in tracks]}
    if lufs is not None:
        order_["lufs"] = lufs
    status, body = await _host("POST", "/api/audio/music/mix", order_, MIX_TIMEOUT_S)
    if not 200 <= status < 300:
        raise media.MediaError(str(body.get("error") or f"the music studio answered HTTP {status}")[:300], status=status)
    meta = body.get("meta") if isinstance(body.get("meta"), dict) else {}
    async with _lock(workspace_id):
        asset = media.Asset(kind="audio", path=media.asset_path(name, suffix=f".{kind}"), prompt=f"mix of {', '.join(sounds)}", model="mixing desk",
                            details={"duration_s": meta.get("duration_s"), "lufs": meta.get("lufs"), "mix": tracks})
        await _store(workspace_id, asset, media._decoded(body.get("audio_b64"), "mix"), user)
    return {"ok": True, **asset.to_dict()}
