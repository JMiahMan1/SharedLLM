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
