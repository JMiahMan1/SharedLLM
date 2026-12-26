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
SHEET_FILES = ("chords.html", "sheet.html", "song.musicxml", "song.mid", "song.chordpro", "song.json")
#: The sheets as they were heard, kept when a person changes them for the first time.
AS_HEARD = "as-heard.json"
#: The single lines and voices of a podcast, so that one line can be changed later. No songs of their own.
PARTS_DIR = f"{media.ASSETS_DIR}/podcast-parts"
SOUNDS = (".wav", ".flac", ".mp3", ".m4a", ".ogg")

_locks: dict[str, asyncio.Lock] = {}
_followers: set[asyncio.Task] = set()


def _lock(workspace_id: str) -> asyncio.Lock:
    return _locks.setdefault(workspace_id, asyncio.Lock())


#: The voices take this much in one breath.
LINE_CHARS, SCRIPT_LINES = 900, 200
_SAID_BY = re.compile(r"^\s*\**([^\W\d_][\w .'-]{0,39}?)\**\s*(?:\(([^()]{1,120})\))?\s*:\**\s*(.*)$")


_MUSIC = re.compile(r"^\s*\[\s*music\s*:\s*(.+?)(?:\s+([\d:.]+)\s*-\s*([\d:.]+))?(\s+under)?\s*\]\s*$", re.IGNORECASE)


def _clock(text: str) -> float:
    minutes, _, seconds = text.rpartition(":")
    return round(60 * float(minutes or 0) + float(seconds), 2)


def _music_line(found: re.Match[str], number: int) -> dict[str, Any]:
    line: dict[str, Any] = {"music": found[1].strip()}
    if found[2]:
        try:
            line |= {"from_s": _clock(found[2]), "to_s": _clock(found[3])}
        except ValueError:
            raise ValueError(f"line {number}: write the times like 1:05-1:32") from None
        if line["to_s"] <= line["from_s"]:
            raise ValueError(f"line {number}: the music must end after it begins")
    return {**line, **({"under": True} if found[4] else {})}


def script(text: str, voices: dict[str, str]) -> dict[str, Any]:
    """Lines ``Name: words`` (or ``Name (amused): words``) as an order for the voices.

    ``[Music: assets/song.wav 1:05-1:32]`` plays that part of a song between two lines; with ``under`` at the end
    it goes on softly under the words: at the beginning of a show, or under the last words.

    A line without a name goes on with whoever spoke last. Long passages are cut between sentences.
    """
    names = {name.strip().casefold(): name.strip() for name in voices if name.strip() and str(voices[name]).strip()}
    said: list[dict[str, Any]] = []
    for number, raw in enumerate(text.splitlines(), 1):
        if not raw.strip():
            continue
        if tune := _MUSIC.match(raw):
            said.append(_music_line(tune, number))
            continue
        found = _SAID_BY.match(raw)
        who = names.get(found.group(1).strip().casefold()) if found else None
        if found and who:
            said.append({"speaker": who, "text": found.group(3).strip(), **({"how": found.group(2).strip()} if found.group(2) else {})})
        elif said and "text" in said[-1]:
            said[-1]["text"] = f"{said[-1]['text']} {raw.strip()}".strip()
        else:
            raise ValueError(f"line {number} does not begin with one of the names: {', '.join(names.values()) or 'none is described'}")
    lines = []
    for line in said:
        if line.get("music"):
            lines.append(line)
            continue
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
    if not any(line.get("text") for line in lines):
        raise ValueError("nobody says anything yet")
    if len(lines) > SCRIPT_LINES:
        raise ValueError(f"{len(lines)} passages are too many for one recording, at most {SCRIPT_LINES}; make it in two parts")
    speaking = {line["speaker"] for line in lines if "speaker" in line}
    return {"speakers": {names[key]: {"how": how.strip()} for key, how in ((n.strip().casefold(), str(h)) for n, h in voices.items())
                         if key in names and names[key] in speaking}, "lines": lines}


def _same_person(name: str, how: str, before: dict[str, str], now: dict[str, Any]) -> str | None:
    """Who this was in the earlier recording: the same name and sound, or the same sound under a name that is gone."""
    if before.get(name) == how:
        return name
    return next((old for old, sound in before.items() if sound == how and old not in now), None)


async def change_talk(workspace_id: str, path: str, talk: dict[str, Any], again: list[int], user: str) -> str:
    """Mark in ``talk`` what stays as it is in the podcast at ``path``; answers with the file that holds its single lines.

    A line stays when its person, words and mood are the same, wherever it now stands. ``again`` are lines (from 1,
    music counts too) that are to be spoken once more although nothing changed.
    """
    known = await media.manifest(workspace_id, user=user)
    details = next((item.get("details") or {} for item in known["assets"] if item.get("path") == path), None)
    parts = (details or {}).get("parts")
    if not details or not parts:
        raise ValueError(f"the single lines of {path} were not kept, so it can only be recorded as a whole")
    before = {str(name): str(how) for name, how in (details.get("voices") or {}).items()}
    people = {name: _same_person(name, voice["how"], before, talk["speakers"]) for name, voice in talk["speakers"].items()}
    for name, old in people.items():
        if old and (parts.get("voices") or {}).get(old):
            talk["speakers"][name]["kept"] = parts["voices"][old]
    there = [dict(line) for line in details.get("lines") or [] if line.get("kept") and line.get("text")]
    for number, line in enumerate(talk["lines"], 1):
        old = people.get(line.get("speaker", ""))
        same = next((one for one in there if old and (one["speaker"], one["text"], one.get("how") or "") == (old, line["text"], line.get("how") or "")), None)
        if same is None:
            continue
        there.remove(same)
        if number in again:
            line["seed"] = int(same.get("seed") or 7) + 1009  # the same words and seed would sound the same
        else:
            line |= {name: same[name] for name in ("kept", "seed", "words", "heard", "missing", "likeness", "takes") if same.get(name) is not None}
    return str(parts["path"])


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


async def _new_file(workspace_id: str, path: str, data: bytes, user: str) -> str:
    """Write under a name nothing has yet; answers with that name."""
    first, dot, suffix = path.rpartition(".")
    for number in range(1, 500):
        path = f"{first}{f'-{number}' if number > 1 else ''}{dot}{suffix}"
        try:
            await ws.write_bytes(workspace_id, path, data, user=user, expected_sha256=ws.CREATE_ONLY)
            return path
        except ws.WorkspaceConflict:
            continue
    raise media.MediaError(f"there are too many files called {first}; choose another name")


async def _store(workspace_id: str, asset: media.Asset, data: bytes, user: str) -> media.Asset:
    """Write the sound under a name nothing has yet: a new take never replaces the one somebody liked."""
    asset.path = await _new_file(workspace_id, asset.path, data, user)
    asset.bytes = len(data)
    asset.made_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    await media._record(workspace_id, asset, user)
    await _keep_steps(workspace_id, asset, user)
    return asset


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
    workspace_id: str, request: dict[str, Any], *, name: str, user: str, source: str = "", material: str = "", wait: bool = False
) -> dict[str, Any]:
    """Order a song or a change of one; answers with the order, or with the finished song when ``wait``.

    ``source`` is what it is made from, ``material`` the file to send for it when that is another one.
    """
    payload = dict(request)
    if material or source:
        payload["source_b64"] = await _coded(workspace_id, material or source, user)
    if request.get("talk"):  # the music goes along with the order, but is not written down with it
        tunes = dict.fromkeys(line["music"] for line in request["talk"]["lines"] if line.get("music"))
        payload["talk"] = {**request["talk"], **({"sounds": {path: await _coded(workspace_id, path, user) for path in tunes}} if tunes else {})}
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


async def _coded(workspace_id: str, path: str, user: str) -> str:
    return base64.b64encode(await ws.read_bytes(workspace_id, path, user=user)).decode("ascii")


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
            asset = await (_save_sheets if job["request"].get("change") == "sheets" else _save)(workspace_id, job, body, user)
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


def written(lines: list[dict[str, Any]]) -> str:
    """The lines as a person writes them, the other way round from ``script``."""
    def clock(seconds: float) -> str:
        return f"{int(seconds // 60)}:{f'{seconds % 60:05.2f}'.rstrip('0').rstrip('.')}"

    return "\n".join(
        f"[Music: {line['music']}{' ' + clock(line.get('from_s') or 0) + '-' + clock(line['to_s']) if line.get('to_s') else ''}{' under' if line.get('under') else ''}]"
        if line.get("music") else f"{line['speaker']}{' (' + line['how'] + ')' if line.get('how') else ''}: {line['text']}" for line in lines)


def _lines_of(talk: dict[str, Any], meta: dict[str, Any]) -> list[dict[str, Any]]:
    """What each line says, when it is said, and where it is kept on its own."""
    told = meta.get("lines") or []
    return [{**line, **(told[at] if at < len(told) else {})} for at, line in enumerate(talk["lines"])]


async def _save(workspace_id: str, job: dict[str, Any], body: dict[str, Any], user: str) -> media.Asset:
    meta = body.get("meta") if isinstance(body.get("meta"), dict) else {}
    request = job["request"]
    if request.get("talk"):
        talk = request["talk"]
        asset = media.Asset(kind="audio", path=job["path"], prompt=f"conversation of {', '.join(talk['speakers'])}", model=str(meta.get("model") or ""), details={
            "duration_s": meta.get("duration_s"), "lufs": meta.get("lufs"), "voices": {name: voice["how"] for name, voice in talk["speakers"].items()},
            "takes": talk.get("takes"), "lines": _lines_of(talk, meta), "lyrics": written(talk["lines"]), "warnings": meta.get("warnings") or None,
            **({"source": job["source"]} if job.get("source") else {})})
        single = (body.get("files") or {}).get("voices.flac")
        if single:  # kept first: a podcast without them can be heard, but not changed
            place = await _new_file(workspace_id, f"{PARTS_DIR}/{job['path'].rsplit('/', 1)[-1].rsplit('.', 1)[0]}.flac", media._decoded(single, "single lines"), user)
            asset.details["parts"] = {"path": place, "voices": meta.get("voices") or {}}
        return await _store(workspace_id, asset, media._decoded(body["audio_b64"], "conversation"), user)
    details = {name: meta.get(name) for name in ("duration_s", "bpm", "key", "seed", "lyrics", "track") if meta.get(name)}
    details.update({name: value for name, value in request.items() if value is not None and name != "duration_s"})
    if meta.get("seed") is not None:
        details["seed"] = meta["seed"]
    if meta.get("words"):
        details["words_heard"] = meta["words"]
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
        for entry in files if str(entry.get("path")).lower().endswith(SOUNDS) and not str(entry.get("path")).startswith(f"{PARTS_DIR}/")]
    sounds.sort(key=lambda item: str(item.get("made_at") or ""), reverse=True)
    there = {str(entry.get("path")) for entry in files}
    sheets = [item for item in told.values() if item.get("kind") == "sheets" and f"{item['path']}/{SHEET_FILES[0]}" in there]
    sheets.sort(key=lambda item: str(item.get("made_at") or ""), reverse=True)
    return {"songs": sounds, "sheets": sheets, "making": making}


async def edit_sheets(workspace_id: str, path: str, changes: dict[str, Any], *, undo: bool, user: str) -> dict[str, Any]:
    """Change sheet music by hand and set all its pages and files again; ``undo`` brings back what was heard."""
    folder = path.rstrip("/")

    async def kept(name: str) -> dict[str, Any] | None:
        try:
            return json.loads(await ws.read_bytes(workspace_id, f"{folder}/{name}", user=user))
        except ws.WorkspaceFileNotFound:
            return None

    async with _lock(workspace_id):
        score, heard = await kept("song.json"), await kept(AS_HEARD)
        if score is None:
            raise ValueError("These sheets were written before they could be changed. Have the chords and notes written once more, then change them.")
        if undo and heard is None:
            raise ValueError("Nothing was changed yet.")
        status, body = await _host("POST", "/api/audio/music/sheets", {"score": heard if undo else score, "changes": {} if undo else changes}, ORDER_TIMEOUT_S)
        if not 200 <= status < 300:
            raise media.MediaError(str(body.get("error") or f"the music studio answered HTTP {status}")[:300], status=status)
        files = {name: media._decoded((body.get("files") or {}).get(name), name) for name in SHEET_FILES}
        if heard is None:
            await ws.write_bytes(workspace_id, f"{folder}/{AS_HEARD}", json.dumps(score).encode(), user=user)
        for name, data in files.items():
            await ws.write_bytes(workspace_id, f"{folder}/{name}", data, user=user)
        known = await media.manifest(workspace_id, user=user)
        before = next((item for item in known["assets"] if item.get("path") == folder), {})
        report = body.get("report") or {}
        details = {**{key: value for key, value in (before.get("details") or {}).items() if key in ("source", "duration_s")}, **report, "files": list(SHEET_FILES)}
        asset = media.Asset(kind="sheets", path=folder, prompt=str(report.get("title") or before.get("prompt") or ""), model="music_sheets",
                            bytes=sum(map(len, files.values())), details=details, made_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
        await media._record(workspace_id, asset, user)
    return {"ok": True, **asset.to_dict()}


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
