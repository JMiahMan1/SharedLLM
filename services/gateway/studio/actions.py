"""Every studio action, once: its request shape, what it does, and how it fails.

The HTTP routes (``routes.py``) and the model's tools (``tools.py``) are two doors
into the same room. Both validate a request with the models below, run the same
handler with the caller's own user name, and turn the same exceptions into the
same status codes, so a person pressing a button and the model in the workspace
chat cannot get different answers to the same request.
"""
from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Annotated, Any, Literal

from pydantic import AliasChoices, BaseModel, Field

from services.gateway import workspace_api as ws
from services.gateway.studio import media, runtime, stl, works
from services.gateway.studio import music as music_mod
from services.gateway.studio import profiles as profiles_mod


class StudioActionError(Exception):
    """A studio action failed; ``status`` is the HTTP code that names why."""

    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


# --- request shapes ------------------------------------------------------------

class WorkspaceBody(BaseModel):
    workspace_id: str


class RunBody(WorkspaceBody):
    action: str = Field(default="test", description="install | test | build | lint")
    timeout: int = Field(default=runtime.DEFAULT_TIMEOUT_S, ge=10, le=1800)


class PreviewBody(WorkspaceBody):
    port: int | None = Field(default=None, ge=1, le=65535)


class VerifyBody(WorkspaceBody):
    run_tests: bool = Field(default=True, description="Also run the project's test step")
    timeout: int = Field(default=runtime.DEFAULT_TIMEOUT_S, ge=10, le=1800)


#: What a picture or a piece of music is described with; models also call it a description.
Prompt = Annotated[str, Field(validation_alias=AliasChoices("prompt", "description"))]


class ImageBody(WorkspaceBody):
    prompt: Prompt
    name: str | None = None
    size: str = Field(default=media.DEFAULT_SIZE)
    model: str | None = None


class NarrationBody(WorkspaceBody):
    text: str
    name: str = "narration"
    voice: str | None = None
    voices: dict[str, str] | None = Field(
        default=None, max_length=12, description="A conversation: who speaks and how each one sounds; text is then lines 'Name: words'")
    takes: int = Field(default=3, ge=1, le=5, description="For a conversation: how often each line is spoken; the best one is used")
    path: str | None = Field(default=None, description="A conversation to change: only new or different lines are spoken")
    again: list[int] = Field(default_factory=list, max_length=200, description="With path: line numbers, from 1, to speak once more")
    wait: bool = Field(default=False, description="For a conversation: answer when it is saved instead of at once")


class MusicBody(WorkspaceBody):
    prompt: Prompt
    name: str | None = None
    seconds: int = Field(default=20, ge=1, le=300)


Track = Literal["vocals", "backing_vocals", "drums", "bass", "guitar", "keyboard", "percussion", "strings", "synth",
                "fx", "brass", "woodwinds", "instruments"]
#: What a song can be taken apart into; "instruments" is everything but the voice.
PARTS = ("vocals", "instruments", "drums", "bass", "guitar", "keyboard")
Seed = Annotated[int | None, Field(default=None, ge=0, le=2**31 - 1, description="The same seed and words give the same song")]


class SongBody(WorkspaceBody):
    prompt: Prompt
    lyrics: str = Field(default="", max_length=6000,
                        description="Words to sing with [Verse]/[Chorus] lines; 'auto' writes them; empty is instrumental")
    seconds: int = Field(default=180, ge=10, le=240)
    name: str = "song"
    key: str | None = Field(default=None, max_length=20, description="C major")
    bpm: int | None = Field(default=None, ge=40, le=220)
    seed: Seed
    versions: int = Field(default=1, ge=1, le=4, description="So many different takes to choose from")
    wait: bool = Field(default=False, description="Answer when the song is saved instead of at once")


class SongChangeBody(WorkspaceBody):
    path: str = Field(..., description="Workspace-relative song (.wav, .mp3)")
    change: Literal["style", "section", "longer", "add", "separate", "accompany", "sheets"]
    prompt: str = Field(default="", description="How it should sound")
    lyrics: str = Field(default="", max_length=6000, description="The words of the whole song, with the new ones in place")
    track: Track | None = Field(default=None, description="For add, separate and accompany")
    from_s: float | None = Field(default=None, ge=0, description="For section")
    to_s: float | None = Field(default=None, ge=0, description="For section")
    seconds: float | None = Field(default=None, ge=1, le=240, description="For longer")
    at: Literal["start", "end"] = Field(default="end", description="For longer")
    closeness: float | None = Field(default=None, ge=0, le=1, description="For style: how near it stays to the song")
    name: str | None = None
    seed: Seed
    wait: bool = Field(default=False, description="Answer when the song is saved instead of at once")


class MixTrack(BaseModel):
    path: str = Field(..., description="Workspace-relative sound file")
    start_s: float = Field(default=0, ge=0, le=7200, description="Where it begins in the mix")
    from_s: float = Field(default=0, ge=0, le=7200, description="Cut: use it from here")
    to_s: float | None = Field(default=None, gt=0, le=7200, description="Cut: up to here")
    gain_db: float = Field(default=0, ge=-60, le=24)
    pan: float = Field(default=0, ge=-1, le=1, description="-1 left, 1 right")
    fade_in_s: float = Field(default=0, ge=0, le=60)
    fade_out_s: float = Field(default=0, ge=0, le=60)
    tempo: float = Field(default=1, ge=0.5, le=2)
    semitones: float = Field(default=0, ge=-12, le=12, description="Higher or lower, at the same tempo")
    bass_db: float = Field(default=0, ge=-24, le=24)
    treble_db: float = Field(default=0, ge=-24, le=24)
    room: float = Field(default=0, ge=0, le=1, description="A little room around it")


class SongMixBody(WorkspaceBody):
    tracks: list[MixTrack] = Field(..., min_length=1, max_length=40)
    name: str = "mix"
    format: Literal["wav", "flac", "mp3"] = "wav"
    lufs: float | None = Field(default=None, ge=-40, le=-6, description="Loudness; -14 is what music services play at")


class SongStepsBody(WorkspaceBody):
    path: str = Field(..., max_length=500, description="Workspace-relative sound, or folder of sheets")


class SheetNote(BaseModel):
    start: int = Field(..., ge=0, description="Sixteenths from the beginning")
    stop: int = Field(..., ge=1)
    pitch: int = Field(..., ge=0, le=127, description="Middle C is 60")
    text: str | None = Field(default=None, max_length=60, description="The syllable sung on it")
    word: int | None = Field(default=None, description="As song.json has it; none for a new word")


class SheetsEditBody(WorkspaceBody):
    path: str = Field(..., max_length=500, description="Workspace-relative folder of the sheets")
    title: str | None = Field(default=None, max_length=120)
    bpm: int | None = Field(default=None, ge=30, le=260)
    transpose: int = Field(default=0, ge=-12, le=12, description="Half steps")
    bars: dict[str, str] | None = Field(default=None, max_length=1000, description="Bar number: its chords, like Am G; empty keeps the chord before")
    sections: dict[str, str] | None = Field(default=None, max_length=200, description="Bar number: the name of the part that begins there")
    notes: list[SheetNote] | None = Field(default=None, max_length=4000, description="All notes of the tune, as song.json has them")
    undo: bool = Field(default=False, description="Back to how it was heard")


class SongForgetBody(WorkspaceBody):
    job_id: str = Field(..., pattern=r"^[0-9a-zA-Z]{6,40}$")


class AnimationBody(WorkspaceBody):
    images: list[str] = Field(..., min_length=1, max_length=12, description="Workspace-relative pictures")
    name: str = "animation"
    kind: Literal["ken_burns", "parallax", "crossfade"] | None = Field(
        default=None, description="Default: crossfade for several pictures, else ken_burns"
    )


class DeckBody(WorkspaceBody):
    markdown: str
    title: str = ""
    footer: str = ""
    replace: bool = Field(default=False, description="Overwrite an existing deck of the same title")


class GameBody(WorkspaceBody):
    title: str
    sprites: dict[str, str] | None = None
    replace: bool = Field(default=False, description="Overwrite an existing game of the same title")


class StlBody(WorkspaceBody):
    path: str = Field(..., description="Workspace-relative path to the .stl file")


class StlPreviewBody(StlBody):
    limit: int = Field(default=20_000, ge=100, le=100_000)


class StlTransformBody(StlBody):
    out_path: str | None = Field(
        default=None,
        description="Workspace-relative .stl to write (default: the first free <name>_edited[_N].stl)",
    )
    scale: float | list[float] = Field(default=1.0, description="Uniform factor, or [x, y, z]")
    rotate: list[float] | None = Field(default=None, description="Degrees about [x, y, z]")
    translate: list[float] | None = Field(default=None, description="Millimetres along [x, y, z]")
    fit: float | None = Field(default=None, description="Scale so the longest side is this")
    center: bool = Field(default=False, description="Put the bounding-box centre on the origin")
    format: str | None = Field(default=None, description="binary | ascii")
    replace: bool = Field(default=False, description="Overwrite an existing out_path")


# --- handlers ------------------------------------------------------------------

async def profile(body: WorkspaceBody, user: str) -> dict[str, Any]:
    entries = await runtime.profile_entries(body.workspace_id, user=user)
    payload = profiles_mod.detect(entries).to_dict()
    payload["all_stacks"] = profiles_mod.all_stacks(entries)
    return payload


async def diagnose(body: WorkspaceBody, user: str) -> dict[str, Any]:
    return await runtime.diagnose(body.workspace_id, user=user)


async def verify(body: VerifyBody, user: str) -> dict[str, Any]:
    return await runtime.verify(
        body.workspace_id, user=user, run_tests=body.run_tests, timeout=body.timeout
    )


async def run(body: RunBody, user: str) -> dict[str, Any]:
    result = await runtime.run_action(body.workspace_id, body.action, user=user, timeout=body.timeout)
    return result.to_dict()


async def preview(body: PreviewBody, user: str) -> dict[str, Any]:
    return await runtime.preview(body.workspace_id, user=user, port=body.port)


async def preview_stop(body: WorkspaceBody, user: str) -> dict[str, Any]:
    return await runtime.stop(body.workspace_id, user=user)


async def assets(body: WorkspaceBody, user: str) -> dict[str, Any]:
    return await media.manifest(body.workspace_id, user=user)


async def image(body: ImageBody, user: str) -> dict[str, Any]:
    asset = await media.generate_image(
        body.workspace_id, body.prompt, name=body.name, size=body.size, model=body.model, user=user
    )
    return asset.to_dict()


async def narration(body: NarrationBody, user: str) -> dict[str, Any]:
    if body.voices:
        try:
            talk = music_mod.script(body.text, body.voices)
            parts = await music_mod.change_talk(body.workspace_id, body.path, talk, body.again, user) if body.path else ""
        except ValueError as exc:
            raise StudioActionError(400, str(exc)) from exc
        return await music_mod.order(body.workspace_id, {"talk": {**talk, "takes": body.takes}}, name=body.name, user=user,
                                     source=body.path or "", material=parts, wait=body.wait)
    if body.path:
        raise StudioActionError(400, "Name the voices of the conversation too")
    asset = await media.narrate(body.workspace_id, body.text, name=body.name, voice=body.voice, user=user)
    return asset.to_dict()


async def music(body: MusicBody, user: str) -> dict[str, Any]:
    asset = await media.compose_music(
        body.workspace_id, body.prompt, name=body.name, seconds=body.seconds, user=user
    )
    return asset.to_dict()


async def song(body: SongBody, user: str) -> dict[str, Any]:
    request = {"prompt": body.prompt.strip(), "duration_s": body.seconds, "lyrics": body.lyrics.strip() or None,
               "key": body.key or None, "bpm": body.bpm, "seed": body.seed}
    if not request["prompt"]:
        raise StudioActionError(400, "Describe how the song should sound")
    request = {k: v for k, v in request.items() if v is not None}
    if body.versions == 1:
        return await music_mod.order(body.workspace_id, request, name=body.name, user=user, wait=body.wait)
    made = await asyncio.gather(*(
        music_mod.order(body.workspace_id, {**request, **({"seed": body.seed + number} if body.seed is not None else {})}, name=body.name, user=user, wait=body.wait)
        for number in range(body.versions)))
    return {"ok": True, "versions": made} if body.wait else {**made[0], "message": f"{body.versions} versions of the song are being made."}


async def song_change(body: SongChangeBody, user: str) -> dict[str, Any]:
    used = {"section": ("from_s", "to_s"), "longer": ("seconds", "at"), "style": ("closeness",),
            "add": ("track",), "separate": ("track",), "accompany": ("track",), "sheets": ()}[body.change]
    request = {"change": body.change, "prompt": body.prompt.strip() or None, "lyrics": body.lyrics.strip() or None,
               "seed": body.seed, **{name: getattr(body, name) for name in used}}
    if body.change == "separate" and body.track not in PARTS:
        raise StudioActionError(400, f"Say what to take out: {', '.join(PARTS)}")
    if body.change in ("add", "accompany") and body.track in (None, "instruments"):
        raise StudioActionError(400, "Say what to add, for example strings")
    stem = body.path.rsplit("/", 1)[-1].rsplit(".", 1)[0]
    if body.change == "sheets":
        title = (body.name or stem.replace("-", " ").replace("_", " ").strip().capitalize())[:120]
        return await music_mod.order(
            body.workspace_id, {"change": "sheets", "title": title, **({"lyrics": body.lyrics.strip()} if body.lyrics.strip() else {})},
            name=body.name or stem, user=user, source=body.path, wait=body.wait)
    name = body.name or f"{stem}-{body.track if 'track' in used and body.track else body.change}"
    return await music_mod.order(
        body.workspace_id, {k: v for k, v in request.items() if v is not None}, name=name, user=user,
        source=body.path, wait=body.wait,
    )


async def song_mix(body: SongMixBody, user: str) -> dict[str, Any]:
    tracks = [track.model_dump(exclude_none=True, exclude_defaults=True) for track in body.tracks]
    return await music_mod.mix(
        body.workspace_id, tracks, name=body.name, kind=body.format, lufs=body.lufs, user=user
    )


async def songs(body: WorkspaceBody, user: str) -> dict[str, Any]:
    return await music_mod.songs(body.workspace_id, user)


async def song_steps(body: SongStepsBody, user: str) -> dict[str, Any]:
    return {"text": await music_mod.how_it_was_made(body.workspace_id, body.path, user)}


async def sheets_edit(body: SheetsEditBody, user: str) -> dict[str, Any]:
    changes = body.model_dump(include={"title", "bpm", "bars", "sections", "notes"}, exclude_none=True)
    if body.transpose:
        changes["transpose"] = body.transpose
    if not changes and not body.undo:
        raise StudioActionError(400, "Say what to change: title, bpm, transpose, bars, sections or notes")
    try:
        return await music_mod.edit_sheets(body.workspace_id, body.path, changes, undo=body.undo, user=user)
    except ValueError as exc:
        raise StudioActionError(400, str(exc)) from exc


async def song_forget(body: SongForgetBody, user: str) -> dict[str, Any]:
    return await music_mod.forget(body.workspace_id, body.job_id, user)


async def animation(body: AnimationBody, user: str) -> dict[str, Any]:
    asset = await media.animate(body.workspace_id, body.images, name=body.name, kind=body.kind, user=user)
    return asset.to_dict()


async def deck(body: DeckBody, user: str) -> dict[str, Any]:
    built = await works.build_deck(
        body.workspace_id, body.markdown, title=body.title, footer=body.footer,
        replace=body.replace, user=user,
    )
    return built.to_dict()


async def game(body: GameBody, user: str) -> dict[str, Any]:
    built = await works.scaffold_game(
        body.workspace_id, body.title, sprites=body.sprites, replace=body.replace, user=user
    )
    return built.to_dict()


async def stl_inspect(body: StlBody, user: str) -> dict[str, Any]:
    return await stl.inspect(body.workspace_id, body.path, user=user)


async def stl_transform(body: StlTransformBody, user: str) -> dict[str, Any]:
    return await stl.transform(
        body.workspace_id,
        body.path,
        out_path=body.out_path,
        scale=body.scale,
        rotate=body.rotate,
        translate=body.translate,
        fit=body.fit,
        center=body.center,
        format=body.format,
        replace=body.replace,
        user=user,
    )


async def stl_preview(body: StlPreviewBody, user: str) -> dict[str, Any]:
    return await stl.preview(body.workspace_id, body.path, limit=body.limit, user=user)


# --- the table both doors read ---------------------------------------------------

Handler = Callable[[Any, str], Awaitable[dict[str, Any]]]


@dataclass(frozen=True)
class Action:
    name: str
    body: type[BaseModel]
    handler: Handler
    description: str
    hint: str


ACTIONS: dict[str, Action] = {
    action.name: action
    for action in (
        Action("profile", WorkspaceBody, profile,
               "Detect the workspace's stack and its exact install/test/build/lint/serve commands.",
               "payload fields: none beyond workspace_id."),
        Action("diagnose", WorkspaceBody, diagnose,
               "Run safe probes (user, HOME, cwd, bash, python3, git) to find out what works in the sandbox shell.",
               "payload fields: none beyond workspace_id."),
        Action("verify", VerifyBody, verify,
               "Prove the workspace works: diagnose the shell, run a one-line program, then the project's tests.",
               "payload fields: run_tests, timeout."),
        Action("run", RunBody, run,
               "Run the detected project's install, test, build or lint step in the sandbox and report the result.",
               "payload fields: action (install|test|build|lint), timeout."),
        Action("preview", PreviewBody, preview,
               "Start the project's dev server, publish its port and return the URL (stops any earlier preview).",
               "payload fields: port (optional)."),
        Action("preview_stop", WorkspaceBody, preview_stop,
               "Stop the preview server and close every port this workspace published.",
               "payload fields: none beyond workspace_id."),
        Action("assets", WorkspaceBody, assets,
               "List the art and audio made for this workspace, with the prompt and model that made each.",
               "payload fields: none beyond workspace_id."),
        Action("image", ImageBody, image,
               "Generate a picture with the household's image model into assets/ and record it in the manifest.",
               "payload fields: prompt, name, size, model."),
        Action("narration", NarrationBody, narration,
               "Speak text, or a podcast of several people, into assets/<name>.wav.",
               "payload fields: text, name, voice; voices ({Name: sound}) with 'Name: words' lines and [Music: path 0:05-0:20];"
               " takes; path, again (change a podcast)."),
        Action("music", MusicBody, music,
               "Compose music from a description into assets/<name>.wav and record it in the manifest.",
               "payload fields: prompt (style, instruments, mood), name, seconds."),
        Action("song", SongBody, song,
               "Write and sing a whole song (up to 4 minutes) into assets/<name>.wav; takes a few minutes.",
               "payload fields: prompt (style, voice, instruments, harmonies), lyrics ([Verse]/[Chorus] lines), seconds,"
               " name, key, bpm, seed, versions."),
        Action("song_change", SongChangeBody, song_change,
               "Change a song of the workspace into a new file: style, one section, longer, add or separate an"
               " instrument or the voices, a band around one voice, or sheets (chords, notes).",
               "payload fields: path, change (style|section|longer|add|separate|accompany|sheets), prompt, lyrics, track, from_s,"
               " to_s, seconds, at, closeness, name, seed."),
        Action("song_mix", SongMixBody, song_mix,
               "Mix, cut, fade, join, retune or convert sounds of the workspace into one file (wav, flac, mp3).",
               "payload fields: tracks ([{path, start_s, from_s, to_s, gain_db, pan, fade_in_s, fade_out_s, tempo,"
               " semitones, bass_db, treble_db, room}]), name, format, lufs."),
        Action("songs", WorkspaceBody, songs,
               "List the songs and sounds of the workspace with their words and settings, and those still being made.",
               "payload fields: none beyond workspace_id."),
        Action("song_steps", SongStepsBody, song_steps,
               "Tell how a sound or sheet music of the workspace was made, step by step.",
               "payload fields: path."),
        Action("sheets_edit", SheetsEditBody, sheets_edit,
               "Correct sheet music by hand: title, tempo, key, chords of a bar, parts, notes and words.",
               "payload fields: path, title, bpm, transpose, bars ({bar: chords}), sections, notes, undo."),
        Action("song_forget", SongForgetBody, song_forget,
               "Take back a song that still waits in the queue, or put away one that failed.",
               "payload fields: job_id."),
        Action("animation", AnimationBody, animation,
               "Bring one or more workspace pictures into motion as assets/<name>.webp.",
               "payload fields: images ([assets/path]), name, kind (ken_burns|parallax|crossfade)."),
        Action("deck", DeckBody, deck,
               "Render Markdown (slides separated by '---') into decks/<slug>/index.html with its source.",
               "payload fields: markdown, title, footer, replace (overwrite an existing deck)."),
        Action("game", GameBody, game,
               "Write a playable single-file canvas game to games/<slug>/index.html with a README.",
               "payload fields: title, sprites ({name: assets/path}), replace (overwrite an existing game)."),
        Action("stl_inspect", StlBody, stl_inspect,
               "Read an STL model and report triangles, size, volume, whether it is watertight, and every warning.",
               "payload fields: path (workspace-relative .stl)."),
        Action("stl_transform", StlTransformBody, stl_transform,
               "Rotate/fit/scale/centre/move an STL model into a NEW file and report the sizes before and after.",
               "payload fields: path, scale, rotate [x,y,z], translate [x,y,z], fit, center, format, out_path, replace."),
        Action("stl_preview", StlPreviewBody, stl_preview,
               "An indexed mesh (positions + faces) of an STL model for drawing it.",
               "payload fields: path, limit."),
    )
}


def error_for(exc: Exception) -> StudioActionError | None:
    """The status code for a studio failure, decided once for both doors."""
    if isinstance(exc, StudioActionError):
        return exc
    if isinstance(exc, works.WorkExists):
        return StudioActionError(409, str(exc))
    if isinstance(exc, (stl.StlError, works.WorkError)):
        return StudioActionError(400, str(exc))
    if isinstance(exc, runtime.ShellUnavailable):
        return StudioActionError(502, str(exc))
    if isinstance(exc, runtime.StudioError):
        return StudioActionError(400, str(exc))
    if isinstance(exc, media.MediaError):
        # The host refusing the request itself is the person's to correct, or to try again later.
        return StudioActionError(exc.status if exc.status in (400, 503) else 502, str(exc))
    if isinstance(exc, ws.WorkspaceConflict):
        return StudioActionError(409, str(exc))
    if isinstance(exc, ws.WorkspaceFileNotFound):
        return StudioActionError(404, str(exc))
    if isinstance(exc, ws.WorkspaceError):
        # The runtime's own refusal keeps its code (404 no such workspace, 403 no
        # capability, 400 bad path); a runtime that could not answer is a 502.
        status = exc.status if exc.status in (400, 403, 404, 409, 413) else 502
        return StudioActionError(status, str(exc))
    return None


async def invoke(name: str, body: BaseModel, user: str) -> dict[str, Any]:
    """Run one action as ``user``; a known failure becomes a :class:`StudioActionError`."""
    action = ACTIONS[name]
    if not isinstance(body, action.body):
        raise TypeError(f"{name} takes {action.body.__name__}, not {type(body).__name__}")
    try:
        return await action.handler(body, user)
    except Exception as exc:
        mapped = error_for(exc)
        if mapped is None:
            raise
        raise mapped from exc
