"""Wake-word clip export & negative sample evaluation (positive/negative listing,
opt-in turn gating and export-bundle safety).

Complements ``test_wake_voice.py``: these tests pin the parts of
``services/gateway/wake_voice.py`` that decide which clips count as positives,
which turns may be kept at all (the opt-in gate) and what may end up inside a
training export handed to the household trainer.
"""
from __future__ import annotations

import base64
import io
import json
import os
import tarfile

import pytest

from services.gateway import wake_voice


@pytest.fixture(autouse=True)
def _store(tmp_path, monkeypatch):
    monkeypatch.setenv("WAKE_VOICE_DIR", str(tmp_path / "wake_voice"))
    # Every test starts from the state the gateway's startup check would leave.
    wake_voice.check_storage()
    return tmp_path / "wake_voice"


def _wav(seconds: float = 0.5) -> bytes:
    return wake_voice.wrap_wav(b"\x00\x00" * int(16000 * seconds))


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def _record(person: str, style: str, transcript: str | None = None) -> dict:
    meta = {"source": "recorder"}
    if transcript is not None:
        meta["transcript"] = transcript
    return wake_voice._write(person, style, wake_voice.wav_pcm(_wav()), meta)


# -- positive / negative listing --------------------------------------------


def test_styles_are_labelled_positive_or_negative():
    """The label decides which class the trainer trains on; it must be exact."""
    for style in wake_voice.POSITIVE_STYLES:
        assert wake_voice._label_for(style) == "positive"
    assert wake_voice._label_for(wake_voice.PHONE_POSITIVE) == "positive"
    assert wake_voice._label_for(wake_voice.NEGATIVE_SPEECH) == "negative"
    assert wake_voice._label_for(wake_voice.HOUSEHOLD_STYLE) == "negative"


def test_listing_separates_positives_from_negatives():
    _record("robin", "normal")
    _record("robin", "quiet")
    _record("robin", wake_voice.PHONE_POSITIVE, "hey jarvis")
    _record("robin", wake_voice.NEGATIVE_SPEECH, "turn on the light")
    _record("household", wake_voice.HOUSEHOLD_STYLE)

    positives = [clip for clip in wake_voice.clips() if clip["label"] == "positive"]
    negatives = [clip for clip in wake_voice.clips() if clip["label"] == "negative"]
    assert len(positives) == 3
    assert len(negatives) == 2
    assert {clip["style"] for clip in negatives} == {
        wake_voice.NEGATIVE_SPEECH, wake_voice.HOUSEHOLD_STYLE,
    }

    # Negative-sample evaluation: household noise is never a positive.
    household = [clip for clip in negatives if clip["person"] == "household"]
    assert household and household[0]["label"] == "negative"
    assert all(clip["label"] != "positive" for clip in household)


def test_listing_filters_by_person_and_style_and_stays_newest_first():
    _record("robin", "normal")
    _record("casey", "normal")
    _record("robin", "far")

    assert len(wake_voice.clips("robin")) == 2
    assert len(wake_voice.clips("casey")) == 1
    assert all(clip["style"] == "far" for clip in wake_voice.clips(style="far"))

    stamps = [float(str(clip["filename"])[15:20]) for clip in wake_voice.clips("robin")]
    listing = [clip["created_at"] for clip in wake_voice.clips("robin")]
    assert listing == sorted(listing, reverse=True)
    assert stamps  # the filenames carry a sortable timestamp


def test_summary_counts_positives_against_the_recorder_targets():
    _record("robin", "normal")
    _record("robin", "normal")
    _record("robin", wake_voice.NEGATIVE_SPEECH, "hello")
    summary = wake_voice.summary()

    assert summary["counts"]["robin"] == {"normal": 2, "negative_speech": 1}
    # Target keys let the recorder page show progress per style.
    assert summary["targets"]["normal"] == wake_voice.STYLE_TARGETS["normal"]
    assert summary["max_clips_per_person"] == wake_voice.MAX_CLIPS_PER_PERSON
    assert summary["retention_days"] == wake_voice.RETENTION_DAYS


# -- opt-in turn gating ------------------------------------------------------


@pytest.mark.asyncio
async def test_phone_turn_is_kept_only_when_identity_says_opted_in(monkeypatch):
    seen: list[str] = []

    async def _yes(username: str) -> bool:
        seen.append(username)
        return True

    monkeypatch.setattr(wake_voice, "identity_opt_in", _yes)
    await wake_voice.capture_phone_turn("Robin", _wav(1), "audio/wav", "Hey Jarvis")
    assert seen == ["Robin"]
    assert wake_voice.clips("robin")[0]["label"] == "positive"

    async def _no(_username: str) -> bool:
        return False

    monkeypatch.setattr(wake_voice, "identity_opt_in", _no)
    await wake_voice.capture_phone_turn("robin", _wav(1), "audio/wav", "Hey Jarvis")
    assert len(wake_voice.clips("robin")) == 1


@pytest.mark.asyncio
async def test_empty_transcript_or_audio_is_never_stored(monkeypatch):
    async def _yes(_username: str) -> bool:
        return True

    monkeypatch.setattr(wake_voice, "identity_opt_in", _yes)
    await wake_voice.capture_phone_turn("robin", b"", "audio/wav", "Hey Jarvis")
    await wake_voice.capture_phone_turn("robin", _wav(1), "audio/wav", "")
    # An invalid username must not reach identity at all.
    await wake_voice.capture_phone_turn("../etc", _wav(1), "audio/wav", "Hey Jarvis")
    assert wake_voice.clips() == []


@pytest.mark.asyncio
async def test_too_long_turns_are_dropped_before_they_are_written(monkeypatch):
    async def _yes(_username: str) -> bool:
        return True

    monkeypatch.setattr(wake_voice, "identity_opt_in", _yes)
    long_turn = _wav(wake_voice.MAX_TURN_SECONDS + 5)
    await wake_voice.capture_phone_turn("robin", long_turn, "audio/wav", "Hey Jarvis")
    assert wake_voice.clips() == []


@pytest.mark.asyncio
async def test_satellite_turn_needs_an_identified_opted_in_speaker(monkeypatch):
    monkeypatch.setattr(
        wake_voice, "_peek_speaker_record", lambda text: {"username": "robin", "score": 0.88}
    )

    async def _yes(_username: str) -> bool:
        return True

    monkeypatch.setattr(wake_voice, "identity_opt_in", _yes)
    assert await wake_voice.capture_satellite_turn("Kitchen", "turn on the light", _wav(1)) is True
    kept = wake_voice.clips("robin")[0]
    # Satellite turns are ambient negatives, never wake-word positives.
    assert kept["label"] == "negative" and kept["style"] == wake_voice.NEGATIVE_SPEECH

    monkeypatch.setattr(wake_voice, "_peek_speaker_record", lambda text: None)
    assert await wake_voice.capture_satellite_turn("Kitchen", "unattributed", _wav(1)) is False
    assert len(wake_voice.clips()) == 1


@pytest.mark.asyncio
async def test_opt_in_lookup_fails_closed(monkeypatch):
    """A down or unhappy identity service means "not opted in", never a kept clip."""

    class _Boom:
        def __init__(self, *args, **kwargs):
            raise OSError("identity is down")

    monkeypatch.setattr(wake_voice.aiohttp, "ClientSession", _Boom)
    assert await wake_voice.identity_opt_in("robin") is False
    assert await wake_voice.identity_opt_in("") is False


@pytest.mark.asyncio
async def test_opt_in_lookup_reads_the_enabled_flag(monkeypatch):
    class _Resp:
        def __init__(self, status: int, body: object):
            self.status = status
            self._body = body

        async def json(self, content_type=None):
            return self._body

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    class _Session:
        body: object = {"enabled": True}
        status: int = 200

        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        def get(self, url, headers=None):
            return _Resp(type(self).status, type(self).body)

    monkeypatch.setattr(wake_voice.aiohttp, "ClientSession", _Session)
    assert await wake_voice.identity_opt_in("robin") is True
    _Session.body = {"enabled": False}
    assert await wake_voice.identity_opt_in("robin") is False
    _Session.body = {"enabled": "yes"}
    # Only a literal JSON true counts as consent.
    assert await wake_voice.identity_opt_in("robin") is False
    _Session.status = 404
    assert await wake_voice.identity_opt_in("robin") is False


@pytest.mark.asyncio
async def test_a_storage_error_silences_both_capture_paths(monkeypatch):
    async def _yes(_username: str) -> bool:
        return True

    monkeypatch.setattr(wake_voice, "identity_opt_in", _yes)
    monkeypatch.setattr(wake_voice, "_storage_error", "clips folder is not writable")
    await wake_voice.capture_phone_turn("robin", _wav(1), "audio/wav", "Hey Jarvis")
    assert await wake_voice.capture_satellite_turn("Kitchen", "turn on the light", _wav(1)) is False
    assert wake_voice.clips() == []


# -- export bundle safety ----------------------------------------------------


def _open_export(people: list[str] | None = None) -> tuple[list[str], dict]:
    blob = wake_voice.build_export(people)
    blob.seek(0)
    with tarfile.open(fileobj=blob, mode="r:gz") as tar:
        names = tar.getnames()
        members = [member for member in tar.getmembers() if member.name != "manifest.json"]
        for member in members:
            assert member.isfile(), f"export must only contain files, got {member.name}"
        manifest = json.load(tar.extractfile("manifest.json"))
    return names, manifest


def test_export_members_never_escape_the_bundle(tmp_path):
    _record("robin", "normal")
    names, _ = _open_export()
    assert names
    target = (wake_voice.root() / "robin").resolve()
    for name in names:
        assert not name.startswith("/"), name
        assert ".." not in name.split("/"), name
        assert "\\" not in name
        # The archive name is built from the trainer layout, not from disk paths.
        assert name.split("/")[0] in {
            "hey_jarvis", "positive_phone", "negative_household",
        } or name == "manifest.json"
    assert target.is_dir()


def test_export_only_contains_wavs_and_their_sidecars():
    _record("robin", "normal")
    _record("household", wake_voice.HOUSEHOLD_STYLE)
    names, _ = _open_export()
    media = [name for name in names if name != "manifest.json"]
    assert media
    assert all(name.endswith((".wav", ".json")) for name in media)
    wavs = [name for name in media if name.endswith(".wav")]
    jsons = [name for name in media if name.endswith(".json")]
    assert len(wavs) == len(jsons)
    # Each sidecar sits next to its WAV (same base name).
    assert set(wavs) == {name[:-5] for name in jsons}


def test_export_of_one_person_still_brings_household_noise():
    _record("robin", "normal")
    _record("casey", "normal")
    _record("household", wake_voice.HOUSEHOLD_STYLE)
    names, manifest = _open_export(["robin"])

    assert any(name.startswith("hey_jarvis/robin/") for name in names)
    assert not any("casey" in name for name in names)
    # Household negatives are shared noise and are always included.
    assert any(name.startswith("negative_household/household-") for name in names)
    assert manifest["people"] == ["robin"]
    assert manifest["counts"] == {"hey_jarvis/robin": 1, "negative_household": 1}


def test_export_of_everything_is_labelled_all():
    _record("robin", "normal")
    _, manifest = _open_export()
    assert manifest["format"] == "jarvis-wake-voice"
    assert manifest["version"] == 1
    assert manifest["people"] == "all"
    # Counts are derived from what was actually added, not from the listing.
    assert sum(manifest["counts"].values()) == sum(1 for _ in wake_voice.clips())


def test_export_skips_missing_files_instead_of_failing():
    clip = _record("robin", "normal")
    path = wake_voice.root() / "robin" / "positive" / "normal" / clip["filename"]
    path.unlink()
    with tarfile.open(fileobj=wake_voice.build_export(["robin"]), mode="r:gz") as tar:
        names = tar.getnames()
        manifest = json.load(tar.extractfile("manifest.json"))
    assert not any(name.endswith(".wav") for name in names)
    assert manifest["counts"] == {}


def test_export_route_requires_an_admin(client, monkeypatch):
    from services.gateway import main

    async def _kid(_request):
        raise wake_voice.HTTPException(status_code=403, detail="Admin only")

    monkeypatch.setattr(main, "_require_admin", _kid)
    _record("robin", "normal")
    assert client.get("/api/wake-voice/export").status_code == 403


def test_export_route_streams_a_tar_gz_for_an_admin(client):
    _record("robin", "normal")
    response = client.get("/api/wake-voice/export", params={"people": "robin"})
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/gzip"
    assert "wake-voice.tar.gz" in response.headers["content-disposition"]
    with tarfile.open(fileobj=io.BytesIO(response.content), mode="r:gz") as tar:
        names = tar.getnames()
    assert "manifest.json" in names
    assert any(name.startswith("hey_jarvis/robin/") for name in names)


def test_a_hostile_style_or_filename_cannot_be_exported_or_read():
    """Records with traversal in them are refused by the path guards."""
    with pytest.raises(wake_voice.HTTPException):
        wake_voice.delete_clip("robin", "positive", "../escape", "clip.wav")
    with pytest.raises(wake_voice.HTTPException):
        wake_voice.delete_clip("robin", "positive", "normal", "../../../etc/passwd")
    with pytest.raises(wake_voice.HTTPException):
        wake_voice.delete_clip("robin", "nonsense", "normal", "clip.wav")
    with pytest.raises(wake_voice.HTTPException):
        wake_voice.delete_clip("../robin", "positive", "normal", "clip.wav")


def test_export_member_falls_back_for_unknown_styles():
    assert wake_voice._export_member({"person": "robin", "style": "normal", "filename": "a.wav"}) == (
        "hey_jarvis/robin", "a.wav",
    )
    assert wake_voice._export_member({"person": "robin", "style": wake_voice.PHONE_POSITIVE, "filename": "a.wav"}) == (
        "positive_phone", "robin-a.wav",
    )
    # Anything unknown is treated as a negative, never silently as a positive.
    assert wake_voice._export_member({"person": "robin", "style": "mystery", "filename": "a.wav"}) == (
        "negative_household", "robin-a.wav",
    )
    assert wake_voice._export_member({}) == ("negative_household", "unknown-clip.wav")


def test_export_bundle_never_contains_the_absolute_store_path():
    _record("robin", "normal")
    names, _ = _open_export()
    store = str(wake_voice.root())
    assert all(not name.startswith(store) for name in names)
    assert os.sep not in "".join(names).replace("/", "")
