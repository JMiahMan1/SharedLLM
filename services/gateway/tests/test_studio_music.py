"""Songs of a workspace: ordered, brought in, never lost, never written over."""
from __future__ import annotations

import asyncio
import base64
import json

import pytest

from services.gateway import workspace_api as ws
from services.gateway.studio import actions, media, music, tools

SOUND = base64.b64encode(b"RIFFsound").decode()


class Host:
    """The model host: answers what the test tells it to."""

    def __init__(self):
        self.asked, self.jobs, self.refuse = [], {}, None

    async def __call__(self, endpoint, payload, timeout, *, method="POST", base_url, internal):
        assert base_url == "http://studio" and internal is False, "the internal secret stays inside"
        self.asked.append((method, endpoint, payload))
        if self.refuse:
            return self.refuse
        if endpoint.endswith("/sheets"):
            number = json.dumps(payload["changes"], sort_keys=True)
            return 200, {"files": {name: base64.b64encode((json.dumps({"made": number}) if name == "song.json" else f"{name} {number}").encode()).decode() for name in music.SHEET_FILES},
                         "report": {"title": "Home", "key": "A", "edited": bool(payload["changes"])}}
        if endpoint.endswith("/mix"):
            return 200, {"audio_b64": SOUND, "meta": {"duration_s": 12.5, "lufs": -14.0}}
        if method == "POST":
            number = f"song{len(self.jobs) + 1:04d}"
            self.jobs[number] = {"id": number, "status": "queued", "position": 1}
            return 202, self.jobs[number]
        number = endpoint.rsplit("/", 1)[1]
        if method == "DELETE":
            if self.jobs[number]["status"] != "queued":
                return 409, {"error": "the job is running and cannot be cancelled"}
            return 200, {"id": number, "status": "cancelled"}
        return (200, self.jobs[number]) if number in self.jobs else (404, {"error": "no such music job"})

    def finish(self, number="song0001"):
        self.jobs[number] = {"id": number, "status": "done", "audio_b64": SOUND,
                             "meta": {"duration_s": 200.1, "bpm": 86, "key": "D major", "seed": 21, "model": "ACE"}}


@pytest.fixture
def files(monkeypatch):
    kept: dict[str, bytes] = {}

    def allowed(path, expected):
        now = kept.get(path)
        if expected and (now is not None if expected == ws.CREATE_ONLY else now is None or ws.sha256(now.decode()) != expected):
            raise ws.WorkspaceConflict(f"{path} changed", 409)

    async def write_file(_id, path, content, *, expected_sha256=None, user, create_parents=True):
        allowed(path, expected_sha256)
        kept[path] = content.encode()

    async def write_bytes(_id, path, data, *, expected_sha256=None, user, create_parents=True):
        allowed(path, expected_sha256)
        kept[path] = data

    async def read_text_exact(_id, path, *, user, max_bytes=0):
        if path not in kept:
            raise ws.WorkspaceFileNotFound(path, 404)
        return kept[path].decode()

    async def read_bytes(_id, path, *, user, **_more):
        if path not in kept:
            raise ws.WorkspaceFileNotFound(path, 404)
        return kept[path]

    async def list_files(_id, path=".", **_more):
        return [{"path": name, "size": len(data)} for name, data in kept.items()]

    for name, fake in (("write_file", write_file), ("write_bytes", write_bytes), ("read_text_exact", read_text_exact),
                       ("read_bytes", read_bytes), ("list_files", list_files)):
        monkeypatch.setattr(ws, name, fake)
    return kept


@pytest.fixture
def host(monkeypatch, files):
    it = Host()
    monkeypatch.setattr(ws, "request", it)
    monkeypatch.setattr(media, "_studio_url", lambda: "http://studio")
    monkeypatch.setattr(music, "LOOK_EVERY_S", 0.01)
    monkeypatch.setattr(music, "_finished", {})
    monkeypatch.setattr(music, "_locks", {})
    return it


async def test_a_song_is_ordered_at_once_and_kept_with_all_it_takes_to_make_it_again(host, files):
    answer = await tools.actions.invoke("song", actions.SongBody(
        workspace_id="w", prompt="folk, harmonies", lyrics="[Verse]\nHome", seconds=200, name="Coming Home", seed=21), "u")
    assert answer["job"]["status"] == "queued" and answer["job"]["path"] == "assets/coming-home.wav"
    assert host.asked[0][2] == {"prompt": "folk, harmonies", "duration_s": 200, "lyrics": "[Verse]\nHome", "seed": 21}
    listed = await music.songs("w", "u")
    assert listed["songs"] == [] and [job["position"] for job in listed["making"]] == [1]
    host.finish()
    for _ in range(100):
        await asyncio.sleep(0.01)
        if "assets/coming-home.wav" in files:
            break
    listed = await music.songs("w", "u")
    assert listed["making"] == [] and json.loads(files[music.JOBS_PATH]) == {"jobs": []}
    details = listed["songs"][0]["details"]
    assert (details["lyrics"], details["seed"], details["bpm"], details["key"]) == ("[Verse]\nHome", 21, 86, "D major")


async def test_a_song_outlives_a_restart_of_this_service(host, files):
    files[music.JOBS_PATH] = json.dumps({"jobs": [
        {"id": "song0001", "status": "queued", "path": "assets/a.wav", "request": {"prompt": "x"}, "ordered_at": 0}]}).encode()
    host.finish()  # nobody here follows it
    assert [song["path"] for song in (await music.songs("w", "u"))["songs"]] == ["assets/a.wav"]


async def test_a_new_take_never_writes_over_another_file(host, files):
    files["assets/song.wav"] = b"the one we love"
    one = asyncio.create_task(tools.call("StudioSongRequest", {"prompt": "x"}, user="u", workspace_id="w"))
    await asyncio.sleep(0.02)
    host.finish()
    assert (await one)["path"] == "assets/song-2.wav" and files["assets/song.wav"] == b"the one we love"


async def test_a_change_sends_the_song_and_only_what_belongs_to_it(host, files):
    files["assets/song.wav"] = b"RIFFold"
    await actions.invoke("song_change", actions.SongChangeBody(
        workspace_id="w", path="assets/song.wav", change="section", from_s=10, to_s=20, prompt="folk", closeness=0.2), "u")
    sent = host.asked[0][2]
    assert sent.pop("source_b64") == base64.b64encode(b"RIFFold").decode()
    assert sent == {"change": "section", "from_s": 10, "to_s": 20, "prompt": "folk"}
    job = (await music.songs("w", "u"))["making"][0]
    assert job["path"] == "assets/song-section.wav" and "source_b64" not in json.dumps(job)


async def test_a_mix_reads_each_file_once_and_is_a_new_file(host, files):
    files["assets/a.wav"] = b"RIFFa"
    made = await actions.invoke("song_mix", actions.SongMixBody(workspace_id="w", format="mp3", name="Both", tracks=[
        {"path": "assets/a.wav", "to_s": 5}, {"path": "assets/a.wav", "start_s": 5, "gain_db": -3}]), "u")
    assert made["path"] == "assets/both.mp3" and files["assets/both.mp3"] == b"RIFFsound"
    tracks = host.asked[0][2]["tracks"]
    assert tracks[1] == {"start_s": 5, "gain_db": -3, "audio_b64": base64.b64encode(b"RIFFa").decode()}


async def test_what_the_studio_refuses_is_said_and_can_be_put_away(host, files):
    host.refuse = (400, {"error": "seconds must be within 1..16 for this song"})
    with pytest.raises(actions.StudioActionError, match="within 1") as refused:
        await actions.invoke("song", actions.SongBody(workspace_id="w", prompt="x"), "u")
    assert refused.value.status == 400
    host.refuse = None
    await actions.invoke("song", actions.SongBody(workspace_id="w", prompt="x"), "u")
    host.jobs["song0001"] = {"id": "song0001", "status": "error", "error": "the cards were needed"}
    assert (await music.songs("w", "u"))["making"][0]["error"] == "the cards were needed"
    await music.forget("w", "song0001", "u")
    assert (await music.songs("w", "u"))["making"] == []


async def test_a_song_that_is_being_made_cannot_be_taken_back(host):
    await actions.invoke("song", actions.SongBody(workspace_id="w", prompt="x"), "u")
    host.jobs["song0001"]["status"] = "running"
    with pytest.raises(actions.StudioActionError, match="cannot be cancelled") as refused:
        await actions.invoke("song_forget", actions.SongForgetBody(workspace_id="w", job_id="song0001"), "u")
    assert refused.value.status == 409


async def test_a_song_the_studio_forgot_is_said_to_be_lost(host):
    await actions.invoke("song", actions.SongBody(workspace_id="w", prompt="x"), "u")
    host.jobs.clear()
    assert "order it again" in (await music.songs("w", "u"))["making"][0]["error"]


def _sheets(host, number="song0001", **report):
    pages = {name: base64.b64encode(f"{name} of {number}".encode()).decode() for name in music.SHEET_FILES}
    host.jobs[number] = {"id": number, "status": "done", "files": pages, "meta": {"report": {"key": "G", "bpm": 82, **report}}}


async def test_chords_and_notes_get_a_folder_of_their_own_and_never_replace_older_ones(host, files):
    files["assets/coming-home.wav"] = b"RIFFold"
    for number in (1, 2):
        waiting = asyncio.create_task(tools.call("StudioSongChangeRequest", {
            "path": "assets/coming-home.wav", "change": "sheets", "lyrics": "[Verse]\nHome", "prompt": "folk"}, user="u", workspace_id="w"))
        await asyncio.sleep(0.02)
        _sheets(host, f"song000{number}", tune_on_pitch_percent=79)
        made = await waiting
        assert made["kind"] == "sheets" and made["details"]["tune_on_pitch_percent"] == 79
    posted = [payload for method, _, payload in host.asked if method == "POST"]
    assert all(set(one) == {"change", "title", "lyrics", "source_b64"} and one["title"] == "Coming home" for one in posted)
    assert files["sheets/coming-home/chords.html"] == b"chords.html of song0001"
    assert files["sheets/coming-home-2/song.mid"] == b"song.mid of song0002"
    listed = await music.songs("w", "u")
    assert {one["path"] for one in listed["sheets"]} == {"sheets/coming-home", "sheets/coming-home-2"} and len(listed["songs"]) == 1
    del files["sheets/coming-home/chords.html"]
    assert [one["path"] for one in (await music.songs("w", "u"))["sheets"]] == ["sheets/coming-home-2"], "a deleted sheet is gone"


@pytest.mark.parametrize("change,track,fine", [
    ("separate", "instruments", True), ("separate", "vocals", True), ("separate", "strings", False),
    ("separate", None, False), ("add", "strings", True), ("add", "instruments", False), ("accompany", None, False),
])
async def test_only_parts_that_can_be_made_are_ordered(host, files, change, track, fine):
    files["assets/song.wav"] = b"RIFFold"
    body = actions.SongChangeBody(workspace_id="w", path="assets/song.wav", change=change, track=track, prompt="folk")
    if fine:
        await actions.invoke("song_change", body, "u")
        assert host.asked[0][2]["track"] == track
    else:
        with pytest.raises(actions.StudioActionError, match="Say what to"):
            await actions.invoke("song_change", body, "u")
        assert host.asked == []


VOICES = {"Ann": "a warm woman", "Mr. Lee": "a calm man", "Nobody": "never speaks"}


def test_a_script_becomes_lines_for_the_voices():
    talk = music.script("**Ann:** Good morning.\nIt is 9:30 already.\n\nmr. lee (amused): (laugh) So early?\nNote: this is Lee.\n" + "ANN: " + "One more word. " * 100, VOICES)
    assert talk["speakers"] == {"Ann": {"how": "a warm woman"}, "Mr. Lee": {"how": "a calm man"}}, "only who speaks"
    assert talk["lines"][0] == {"speaker": "Ann", "text": "Good morning. It is 9:30 already."}
    assert talk["lines"][1] == {"speaker": "Mr. Lee", "how": "amused", "text": "(laugh) So early? Note: this is Lee."}
    rest = [line["text"] for line in talk["lines"][2:]]
    assert len(rest) == 2 and all(len(one) <= music.LINE_CHARS and one.endswith(".") for one in rest)
    assert " ".join(rest) == ("One more word. " * 100).strip(), "not a word is lost"
    endless = music.script("Ann: " + "word " * 400, VOICES)["lines"]
    assert " ".join(line["text"] for line in endless).split() == ["word"] * 400


@pytest.mark.parametrize("text,why", [("Hello there", "line 1 does not begin with"), ("  ", "nobody says anything"), ("Ann:", "nobody says anything"),
                                      ("Ann: a\nMr. Lee: b\n" * 101, "at most 200")])
def test_a_script_nobody_can_speak_says_why(text, why):
    with pytest.raises(ValueError, match=why):
        music.script(text, VOICES)


async def test_a_podcast_is_ordered_with_the_narration_tool_and_keeps_its_script(host, files):
    waiting = asyncio.create_task(tools.call("StudioNarrationRequest", {
        "name": "Porch talk", "text": "Ann: Welcome.\nMr. Lee (amused): Thank you.", "voices": VOICES}, user="u", workspace_id="w"))
    await asyncio.sleep(0.02)
    host.jobs["song0001"] = {"id": "song0001", "status": "done", "audio_b64": SOUND, "meta": {"duration_s": 4.2, "lines": [{"speaker": "Ann", "start_s": 0, "end_s": 1}]}}
    made = await waiting
    assert made["path"] == "assets/porch-talk.wav" and files["assets/porch-talk.wav"] == b"RIFFsound"
    assert host.asked[0][2]["talk"]["lines"][1] == {"speaker": "Mr. Lee", "text": "Thank you.", "how": "amused"}
    assert made["details"]["lyrics"] == "Ann: Welcome.\nMr. Lee (amused): Thank you." and made["details"]["lines"][0]["end_s"] == 1
    with pytest.raises(actions.StudioActionError, match="does not begin with one of the names: Ann") as refused:
        await actions.invoke("narration", actions.NarrationBody(workspace_id="w", text="Hello", voices={"Ann": "warm"}), "u")
    assert refused.value.status == 400


async def _finished(host, files, body, number, path, **meta):
    """Order something, let the host finish it, wait until it is saved."""
    await actions.invoke(*body, "u")
    host.finish(number)
    host.jobs[number]["meta"].update(meta)
    for _ in range(100):
        await asyncio.sleep(0.01)
        if path in files and not json.loads(files[music.JOBS_PATH])["jobs"]:
            return
    raise AssertionError(f"{path} never came: {sorted(files)}")


async def test_every_finished_sound_has_its_steps_next_to_it(host, files):
    files["assets/rain.wav"] = b"RIFFrain"
    await _finished(host, files, ("song", actions.SongBody(workspace_id="w", prompt="warm folk", lyrics="[Verse]\nHome again", name="Home", seed=21)),
                    "song0001", "assets/home.wav", bpm=86.13)
    note = files["assets/home.how-it-was-made.txt"].decode()
    assert "1. A new song: assets/home.wav" in note and "Asked for: warm folk" in note and "Home again" in note and "Seed: 21" in note
    again = json.loads(note.split("POST /api/studio/music/song\n")[1])
    assert actions.SongBody(**again).model_dump(include={"prompt", "lyrics", "seed", "seconds", "bpm"}) == {
        "prompt": "warm folk", "lyrics": "[Verse]\nHome again", "seed": 21, "seconds": 200, "bpm": 86}

    await _finished(host, files, ("song_change", actions.SongChangeBody(workspace_id="w", path="assets/home.wav", change="add", track="strings", name="Home strings")),
                    "song0002", "assets/home-strings.wav")
    await actions.invoke("song_mix", actions.SongMixBody(workspace_id="w", name="Final", format="mp3", tracks=[
        actions.MixTrack(path="assets/home-strings.wav", gain_db=-3, fade_out_s=2), actions.MixTrack(path="assets/rain.wav", start_s=1.5), actions.MixTrack(path="assets/home.wav")]), "u")
    note = files["assets/final.how-it-was-made.txt"].decode()
    steps = [line for line in note.splitlines() if line[:1].isdigit()]
    assert steps == ["1. A new song: assets/home.wav", "2. A voice or an instrument added: assets/home-strings.wav", "3. assets/rain.wav", "4. Sounds mixed together: assets/final.mp3"]
    assert "Part: strings" in note and "nothing is known about how it was made" in note
    assert "Track assets/home-strings.wav: volume -3 dB, fades out over 2" in note and "Track assets/home.wav: as it is" in note
    actions.SongMixBody(**json.loads(note.split("POST /api/studio/music/mix\n")[1]))
    actions.SongChangeBody(**json.loads(note.split("POST /api/studio/music/change\n")[1].splitlines()[0]))
    told = await actions.invoke("song_steps", actions.SongStepsBody(workspace_id="w", path="assets/final.mp3"), "u")
    assert told["text"] == note
    assert [one["path"] for one in (await music.songs("w", "u"))["songs"] if one["path"].endswith(".txt")] == []


async def test_a_podcast_keeps_its_voices_and_script_as_steps(host, files):
    await _finished(host, files, ("narration", actions.NarrationBody(workspace_id="w", name="Porch", text="Ann: Welcome.\nMr. Lee (amused): Thanks.", voices=VOICES)),
                    "song0001", "assets/porch.wav")
    note = files["assets/porch.how-it-was-made.txt"].decode()
    assert "Voice of Ann: a warm woman" in note and "Mr. Lee (amused): Thanks." in note
    again = actions.NarrationBody(**json.loads(note.split("POST /api/studio/assets/narration\n")[1]))
    assert music.script(again.text, again.voices)["lines"][1] == {"speaker": "Mr. Lee", "how": "amused", "text": "Thanks."}


async def test_a_song_is_kept_even_when_its_steps_cannot_be_written(host, files, monkeypatch):
    write = ws.write_file

    async def full(_id, path, content, **more):
        if path.endswith(".txt"):
            raise ws.WorkspaceError("disk full", 507)
        await write(_id, path, content, **more)

    monkeypatch.setattr(ws, "write_file", full)
    await _finished(host, files, ("song", actions.SongBody(workspace_id="w", prompt="folk", name="Home")), "song0001", "assets/home.wav")
    assert [one["path"] for one in (await music.songs("w", "u"))["songs"]] == ["assets/home.wav"]


def test_sounds_that_name_each_other_do_not_go_round_for_ever():
    from services.gateway.studio import steps
    text = steps.story("a.wav", [{"path": "a.wav", "details": {"source": "b.wav", "change": "add"}}, {"path": "b.wav", "details": {"source": "a.wav", "change": "add"}}])
    assert text.count("A voice or an instrument added") == 2


# --- podcasts with music, changed line by line ---


def test_music_stands_between_the_lines_of_a_script_and_is_written_back_the_same():
    text = "[Music: assets/coming home.wav 0:00-0:14 under]\nAnn: Welcome.\nIt is late.\n[music: song/a.mp3 1:05.5-1:32]\nMr. Lee (amused): Yes.\n[Music: song/b.wav]"
    lines = music.script(text, VOICES)["lines"]
    assert lines[0] == {"music": "assets/coming home.wav", "from_s": 0, "to_s": 14, "under": True}
    assert lines[1]["text"] == "Welcome. It is late." and lines[2] == {"music": "song/a.mp3", "from_s": 65.5, "to_s": 92} and lines[4] == {"music": "song/b.wav"}
    assert music.script(music.written(lines), VOICES)["lines"] == lines
    for wrong, why in (("Ann: a\n[Music: x.wav 0:20-0:10]", "line 2: the music must end"), ("[Music: x.wav]", "nobody says anything"), ("[Music: x.wav]\nand so on", "line 2 does not begin")):
        with pytest.raises(ValueError, match=why):
            music.script(wrong, VOICES)


async def _podcast(host, files):
    files["assets/song.wav"] = b"RIFFsong"
    body = actions.NarrationBody(workspace_id="w", name="Porch", text="[Music: assets/song.wav 0:00-0:10 under]\nAnn: Welcome.\nMr. Lee: Thanks.\nAnn: Goodbye.", voices=VOICES)
    await actions.invoke("narration", body, "u")
    host.jobs["song0001"] = {"id": "song0001", "status": "done", "audio_b64": SOUND, "files": {"voices.flac": base64.b64encode(b"fLaC").decode()}, "meta": {
        "duration_s": 9, "voices": {"Ann": [6, 8], "Mr. Lee": [8, 10]},
        "lines": [{"music": "assets/song.wav", "start_s": 0, "end_s": 10}, *({"speaker": who, "start_s": at, "end_s": at + 1, "kept": [at, at + 1], "words": 1, "heard": 1} for at, who in enumerate(["Ann", "Mr. Lee", "Ann"]))]}}
    await music.songs("w", "u")
    return host.asked[0][2]


async def test_a_podcast_takes_its_music_along_and_keeps_its_single_lines(host, files):
    sent = await _podcast(host, files)
    assert sent["talk"]["takes"] == 3 and base64.b64decode(sent["talk"]["sounds"]["assets/song.wav"]) == b"RIFFsong"
    listed = await music.songs("w", "u")
    assert [one["path"] for one in listed["songs"]] == ["assets/porch.wav", "assets/song.wav"], "the single lines are no songs"
    details = listed["songs"][0]["details"]
    assert files[details["parts"]["path"]] == b"fLaC" and details["lines"][2]["text"] == "Thanks." and details["lines"][2]["kept"] == [1, 2]
    assert "sounds" not in json.dumps(details)


async def test_only_lines_that_changed_are_spoken_again(host, files):
    await _podcast(host, files)
    await actions.invoke("narration", actions.NarrationBody(
        workspace_id="w", path="assets/porch.wav", name="Porch", again=[1], voices={"Ann": "a warm woman", "George": "a calm man"},
        text="Ann: Goodbye.\nGeorge: Thanks.\nAnn: Welcome home."), "u")
    sent = next(payload for method, _, payload in reversed(host.asked) if method == "POST")
    assert base64.b64decode(sent["source_b64"]) == b"fLaC", "the single lines are sent, not the finished podcast"
    goodbye, thanks, new = sent["talk"]["lines"]
    assert "kept" not in goodbye and goodbye["seed"] == 1016, "asked to say it once more: another seed"
    assert thanks["kept"] == [1, 2] and thanks["speaker"] == "George", "another name is still the same person"
    assert "kept" not in new and sent["talk"]["speakers"]["Ann"]["kept"] == [6, 8] and sent["talk"]["speakers"]["George"]["kept"] == [8, 10]
    job = (await music.songs("w", "u"))["making"][0]
    assert job["source"] == "assets/porch.wav" and "source_b64" not in json.dumps(job)


async def test_a_person_who_sounds_different_now_says_everything_anew(host, files):
    await _podcast(host, files)
    await actions.invoke("narration", actions.NarrationBody(
        workspace_id="w", path="assets/porch.wav", name="Porch", voices={"Ann": "an old woman", "Mr. Lee": "a calm man"}, text="Ann: Welcome.\nMr. Lee: Thanks."), "u")
    sent = next(payload for method, _, payload in reversed(host.asked) if method == "POST")["talk"]
    assert "kept" not in sent["speakers"]["Ann"] and "kept" not in sent["lines"][0] and sent["lines"][1]["kept"] == [1, 2]


async def test_an_old_podcast_says_that_it_can_only_be_recorded_as_a_whole(host, files):
    files["assets/old.wav"] = b"RIFF"
    with pytest.raises(actions.StudioActionError, match="only be recorded as a whole") as refused:
        await actions.invoke("narration", actions.NarrationBody(workspace_id="w", path="assets/old.wav", text="Ann: Hi.", voices=VOICES), "u")
    assert refused.value.status == 400


async def test_several_versions_of_a_song_are_ordered_with_different_seeds(host, files):
    await actions.invoke("song", actions.SongBody(workspace_id="w", prompt="folk", name="Home", seed=5, versions=3), "u")
    assert sorted(payload["seed"] for method, _, payload in host.asked if method == "POST") == [5, 6, 7]
    for number in (1, 2, 3):
        host.finish(f"song000{number}")
        host.jobs[f"song000{number}"]["meta"]["words"] = {"words": 10, "heard": 10 - number, "missing": []}
    listed = await music.songs("w", "u")
    assert sorted(one["path"] for one in listed["songs"]) == ["assets/home-2.wav", "assets/home-3.wav", "assets/home.wav"]
    assert sorted(one["details"]["words_heard"]["heard"] for one in listed["songs"]) == [7, 8, 9]


async def test_sheet_music_is_changed_in_place_and_can_go_back(host, files):
    edit = lambda **change: tools.call("StudioSheetsEditRequest", {"path": "sheets/home", **change}, user="u", workspace_id="w")  # noqa: E731
    files["sheets/home/song.json"] = b'{"heard": 1}'
    files[media.MANIFEST_PATH] = json.dumps({"assets": [{"kind": "sheets", "path": "sheets/home", "details": {"source": "assets/home.wav", "key": "G"}}]}).encode()
    files["sheets/home/chords.html"] = b"old"
    made = await edit(bars={"3": "Am"}, transpose=2, notes=[{"start": 0, "stop": 4, "pitch": 60}])
    assert host.asked[-1][2] == {"score": {"heard": 1}, "changes": {"bars": {"3": "Am"}, "transpose": 2, "notes": [{"start": 0, "stop": 4, "pitch": 60}]}}
    assert made["details"]["source"] == "assets/home.wav" and made["details"]["key"] == "A" and files["sheets/home/chords.html"].startswith(b"chords.html {")
    await edit(title="Home")
    assert files["sheets/home/as-heard.json"] == b'{"heard": 1}', "what was heard is kept from before the first change"
    back = await edit(undo=True)
    assert host.asked[-1][2] == {"score": {"heard": 1}, "changes": {}} and back["details"]["edited"] is False
    assert len(json.loads(files[media.MANIFEST_PATH])["assets"]) == 1
    with pytest.raises(actions.StudioActionError, match="Say what to change"):
        await edit()
    del files["sheets/home/song.json"]
    with pytest.raises(actions.StudioActionError, match="written once more"):
        await edit(title="x")
