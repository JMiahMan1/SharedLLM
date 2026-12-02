"""Wake-word recordings: on-disk storage, roles, labelling, retention, export, privacy."""
import base64
import json
import logging
import os
import tarfile
import time

import pytest

from services.gateway import wake_voice
from services.gateway.main import app


@pytest.fixture(autouse=True)
def _store(tmp_path, monkeypatch):
    monkeypatch.setenv("WAKE_VOICE_DIR", str(tmp_path / "wake_voice"))
    # Every test starts from the state the gateway's startup check would leave.
    wake_voice.check_storage()
    return tmp_path / "wake_voice"


def _wav(seconds=0.5, sample=0):
    frames = b"\x00\x00" * int(16000 * seconds)
    if sample:
        frames = (sample.to_bytes(2, "little", signed=True)) * int(16000 * seconds)
    return wake_voice.wrap_wav(frames)


def _b64(data):
    return base64.b64encode(data).decode()


def _non_admin(monkeypatch):
    from services.gateway import main

    async def _strict(_key):
        return {"user": "robin", "is_admin": False, "family_role": "child"}

    monkeypatch.setattr(main, "_resolve_strict_identity", _strict)
    from fastapi.testclient import TestClient

    return TestClient(app, headers={"Authorization": "Bearer test-token", "X-API-Key": "test-token"})


def test_upload_stores_the_layout_and_refuses_anything_else(client):
    body = {
        "person": "robin", "style": "normal", "audio_b64": _b64(_wav()),
        "room": "Kitchen", "device": "browser",
    }
    response = client.post("/api/wake-voice/recordings", json=body)
    assert response.status_code == 200
    clip = response.json()["clip"]
    assert clip["person"] == "robin" and clip["label"] == "positive" and clip["style"] == "normal"
    path = wake_voice.root() / "robin" / "positive" / "normal" / clip["filename"]
    assert path.is_file()
    sidecar = json.loads(path.with_suffix(".json").read_text())
    assert sidecar["person"] == "robin" and sidecar["label"] == "positive"
    assert sidecar["room"] == "Kitchen" and sidecar["source"] == "recorder"
    assert wake_voice.wav_pcm(path.read_bytes())  # still the household format

    assert client.post("/api/wake-voice/recordings", json={**body, "audio_b64": _b64(b"not a wav")}).status_code == 422
    assert client.post("/api/wake-voice/recordings", json={**body, "audio_b64": ""}).status_code == 400
    assert client.post("/api/wake-voice/recordings", json={**body, "style": "made-up"}).status_code == 422
    wrong_rate = bytearray(_wav())
    wrong_rate[24:28] = (8000).to_bytes(4, "little")
    assert client.post(
        "/api/wake-voice/recordings", json={**body, "audio_b64": _b64(bytes(wrong_rate))},
    ).status_code == 422
    too_long = wake_voice.wrap_wav(b"\x00\x00" * 16000 * 11)
    assert client.post("/api/wake-voice/recordings", json={**body, "audio_b64": _b64(too_long)}).status_code == 422


def test_household_takes_are_split_into_two_second_clips(client):
    response = client.post("/api/wake-voice/recordings", json={
        "person": "household", "style": "household", "audio_b64": _b64(_wav(5)),
    })
    assert response.status_code == 200
    assert len(response.json()["clips"]) == 3
    assert all(clip["person"] == "household" and clip["label"] == "negative" for clip in response.json()["clips"])
    assert all(clip["seconds"] <= 2.0 for clip in response.json()["clips"])


def test_list_play_and_delete(client):
    clip = client.post("/api/wake-voice/recordings", json={
        "person": "robin", "style": "quiet", "audio_b64": _b64(_wav()),
    }).json()["clip"]
    listing = client.get("/api/wake-voice/clips", params={"person": "robin"}).json()["clips"]
    assert [row["filename"] for row in listing] == [clip["filename"]]
    played = client.get(clip["url"])
    assert played.status_code == 200 and played.content[:4] == b"RIFF"
    assert client.delete(f"/api/wake-voice/clips/robin/positive/quiet/{clip['filename']}").status_code == 200
    assert client.get("/api/wake-voice/clips", params={"person": "robin"}).json()["clips"] == []
    assert client.delete(f"/api/wake-voice/clips/robin/positive/quiet/{clip['filename']}").status_code == 404


def test_delete_all_for_one_person_leaves_others(client):
    for person in ("robin", "casey"):
        client.post("/api/wake-voice/recordings", json={
            "person": person, "style": "normal", "audio_b64": _b64(_wav()),
        })
    assert client.delete("/api/wake-voice/people/robin").json()["removed"] == 1
    assert not (wake_voice.root() / "robin").exists()
    assert (wake_voice.root() / "casey").exists()


def test_only_parents_and_admins_may_use_the_recorder(client, monkeypatch):
    body = {"person": "robin", "style": "normal", "audio_b64": _b64(_wav())}
    assert client.get("/api/wake-voice/summary").status_code == 200
    kid = _non_admin(monkeypatch)
    assert kid.get("/api/wake-voice/summary").status_code == 403
    assert kid.get("/api/wake-voice/clips").status_code == 403
    assert kid.post("/api/wake-voice/recordings", json=body).status_code == 403


@pytest.mark.asyncio
async def test_a_phone_turn_is_labelled_by_its_words(monkeypatch):
    async def _yes(_username):
        return True

    monkeypatch.setattr(wake_voice, "identity_opt_in", _yes)
    await wake_voice.capture_phone_turn("robin", _wav(1), "audio/wav", "Hey, Jarvis! Turn on the light")
    await wake_voice.capture_phone_turn("robin", _wav(1), "audio/wav", "please turn on the light")
    summary = wake_voice.summary()["counts"]["robin"]
    assert summary["positive_phone"] == 1
    assert summary["negative_speech"] == 1


@pytest.mark.asyncio
async def test_an_opted_out_phone_turn_is_dropped(monkeypatch):
    async def _no(_username):
        return False

    monkeypatch.setattr(wake_voice, "identity_opt_in", _no)
    await wake_voice.capture_phone_turn("robin", _wav(1), "audio/wav", "Hey Jarvis")
    assert wake_voice.clips() == []


@pytest.mark.asyncio
async def test_a_satellite_turn_is_kept_only_for_an_opted_in_speaker(monkeypatch):
    records = {"turn on the light": {"username": "robin", "score": 0.91}}
    monkeypatch.setattr(wake_voice, "_peek_speaker_record", lambda text: records.get(text))

    async def _yes(_username):
        return True

    async def _no(_username):
        return False

    monkeypatch.setattr(wake_voice, "identity_opt_in", _yes)
    assert await wake_voice.capture_satellite_turn("Kitchen", "turn on the light", _wav(1), "Kitchen") is True
    stored = wake_voice.clips()[0]
    assert stored["person"] == "robin" and stored["style"] == "negative_speech"
    assert stored["speaker"] == "robin" and stored["confidence"] == 0.91

    monkeypatch.setattr(wake_voice, "identity_opt_in", _no)
    assert await wake_voice.capture_satellite_turn("Kitchen", "turn on the light", _wav(1)) is False
    assert await wake_voice.capture_satellite_turn("Kitchen", "nobody said this", _wav(1)) is False
    assert len(wake_voice.clips()) == 1


def test_retention_keeps_the_newest_and_drops_old_days(monkeypatch):
    monkeypatch.setattr(wake_voice, "MAX_CLIPS_PER_PERSON", 3)
    for _ in range(5):
        wake_voice._write("robin", "normal", wake_voice.wav_pcm(_wav()), {})
        time.sleep(0.002)
    assert len(wake_voice.clips("robin")) == 3
    # An old clip is removed even when the count is under the cap.
    old = wake_voice.clips("robin")[0]["filename"]
    path = wake_voice.root() / "robin" / "positive" / "normal" / old
    sidecar = json.loads(path.with_suffix(".json").read_text())
    sidecar["created_at"] = "2020-01-01T00:00:00+00:00"
    path.with_suffix(".json").write_text(json.dumps(sidecar))
    wake_voice.prune_all()
    assert all(clip["filename"] != old for clip in wake_voice.clips("robin"))


def test_purge_and_orphans_remove_only_that_person(client):
    for person in ("robin", "gone"):
        client.post("/api/wake-voice/recordings", json={
            "person": person, "style": "normal", "audio_b64": _b64(_wav()),
        })
    headers = {"X-Internal-Secret": wake_voice.INTERNAL_SECRET}
    assert client.post("/internal/users/robin/purge", json={}, headers=headers).status_code == 200
    assert not (wake_voice.root() / "robin").exists()
    assert (wake_voice.root() / "gone").exists()
    report = client.post("/internal/orphans", json={"usernames": ["robin"], "clean": True}, headers=headers)
    assert report.json()["orphans"] == ["gone"]
    assert not (wake_voice.root() / "gone").exists()
    assert client.post("/internal/orphans", json={"usernames": []}).status_code == 403


def test_internal_turn_route_checks_the_secret_and_never_echoes_content(client, monkeypatch):
    calls = []

    async def _capture(source, transcript, audio, room=""):
        calls.append((source, transcript, len(audio), room))
        return True

    monkeypatch.setattr(wake_voice, "capture_satellite_turn", _capture)
    body = {"source": "Kitchen", "transcript": "turn on the light", "audio_b64": _b64(_wav())}
    assert client.post("/internal/wake-voice/turn", json=body).status_code == 403
    ok = client.post("/internal/wake-voice/turn", json=body, headers={"X-Internal-Secret": wake_voice.INTERNAL_SECRET})
    assert ok.status_code == 200 and ok.json() == {"stored": True}
    assert calls and calls[0][1] == "turn on the light"
    assert client.post(
        "/internal/wake-voice/turn", json={"transcript": "", "audio_b64": ""},
        headers={"X-Internal-Secret": wake_voice.INTERNAL_SECRET},
    ).status_code == 422


@pytest.mark.asyncio
async def test_transcripts_and_audio_never_reach_the_logs(monkeypatch, caplog):
    async def _yes(_username):
        return True

    monkeypatch.setattr(wake_voice, "identity_opt_in", _yes)
    caplog.set_level("DEBUG", logger="gateway.wake_voice")
    await wake_voice.capture_phone_turn("robin", _wav(1), "audio/wav", "hey jarvis the secret words")
    text = caplog.text.lower()
    assert "secret words" not in text
    assert "hey jarvis" not in text
    assert "kept one phone turn for robin" in text


def test_export_uses_the_trainers_layout_and_a_manifest():
    wake_voice._write("robin", "normal", wake_voice.wav_pcm(_wav()), {})
    wake_voice._write("robin", "positive_phone", wake_voice.wav_pcm(_wav()), {"transcript": "hey jarvis"})
    wake_voice._write("robin", "negative_speech", wake_voice.wav_pcm(_wav()), {})
    wake_voice._write("household", "household", wake_voice.wav_pcm(_wav()), {})
    blob = wake_voice.build_export(["robin"])
    blob.seek(0)
    with tarfile.open(fileobj=blob, mode="r:gz") as tar:
        names = tar.getnames()
        manifest = json.load(tar.extractfile("manifest.json"))
    assert any(name.startswith("hey_jarvis/robin/") and name.endswith(".wav") for name in names)
    assert any(name.startswith("positive_phone/robin-") and name.endswith(".wav") for name in names)
    assert any(name.startswith("negative_household/robin-") and name.endswith(".wav") for name in names)
    assert any(name.startswith("negative_household/household-") for name in names)
    # Every WAV carries its sidecar.
    assert sum(name.endswith(".json") for name in names if name != "manifest.json") == 4
    assert manifest["counts"] == {"hey_jarvis/robin": 1, "negative_household": 2, "positive_phone": 1}


def test_startup_check_creates_the_clips_folder():
    folder = wake_voice.root()
    folder.rmdir()  # the autouse fixture already proved it can be created
    assert wake_voice.check_storage() == ""
    assert wake_voice.storage_error() == ""
    assert folder.is_dir()


def test_a_read_only_folder_logs_once_and_the_write_routes_answer_503(client, caplog):
    if os.geteuid() == 0:
        pytest.skip("root ignores directory permissions, so the folder stays writable")
    folder = wake_voice.root()
    assert wake_voice.check_storage() == ""
    folder.chmod(0o500)
    try:
        with caplog.at_level(logging.ERROR, logger="gateway.wake_voice"):
            message = wake_voice.check_storage()
        assert str(folder) in message
        assert f"uid {os.getuid()}" in message
        assert message.endswith("recordings are disabled")
        assert sum(message in record.getMessage() for record in caplog.records) == 1  # one clear error

        body = {"person": "robin", "style": "normal", "audio_b64": _b64(_wav())}
        refused = client.post("/api/wake-voice/recordings", json=body)
        assert refused.status_code == 503
        assert refused.json()["detail"] == message

        turn = client.post(
            "/internal/wake-voice/turn",
            json={"source": "Kitchen", "transcript": "turn on the light", "audio_b64": _b64(_wav())},
            headers={"X-Internal-Secret": wake_voice.INTERNAL_SECRET},
        )
        assert turn.status_code == 503
        assert turn.json()["detail"] == message
        assert not any(folder.glob("**/*.wav"))  # nothing was half-written
    finally:
        folder.chmod(0o700)
    # The next check (as the next deploy/startup would run) clears the error.
    assert wake_voice.check_storage() == ""
