"""HomeHub forwards a satellite turn to the gateway's opt-in store, without waiting for it."""
import asyncio
import io
import wave

import pytest

from services.homehub import voice_pipeline


def _settings(**overrides):
    values = {"jarvis_url": "http://gateway:11435", "internal_secret": "secret"}
    values.update(overrides)
    return voice_pipeline.VoiceSettings(**values)


def test_the_command_audio_becomes_the_household_wav():
    raw = b"\x01\x00" * 16000
    with wave.open(io.BytesIO(voice_pipeline._wav_bytes(raw))) as w:
        assert w.getnchannels() == 1
        assert w.getsampwidth() == 2
        assert w.getframerate() == 16000
        assert w.getnframes() == 16000


@pytest.mark.asyncio
async def test_a_turn_is_forwarded_in_the_background(monkeypatch):
    sent = []

    async def _send(settings, text, context, wav):
        sent.append((settings, text, context, wav))

    monkeypatch.setattr(voice_pipeline, "_send_training_turn", _send)
    voice_pipeline._schedule_training_turn(
        _settings(), "turn on the light", {"satellite_name": "Kitchen", "area": "Kitchen"}, b"\x00\x00" * 100,
    )
    await asyncio.sleep(0)
    assert sent and sent[0][1] == "turn on the light"
    assert sent[0][2]["satellite_name"] == "Kitchen"
    assert sent[0][3][:4] == b"RIFF"


@pytest.mark.asyncio
async def test_nothing_is_forwarded_without_the_secret_or_audio(monkeypatch):
    sent = []

    async def _send(*args):
        sent.append(args)

    monkeypatch.setattr(voice_pipeline, "_send_training_turn", _send)
    voice_pipeline._schedule_training_turn(_settings(internal_secret=""), "hello", {}, b"\x00\x00")
    voice_pipeline._schedule_training_turn(_settings(), "", {}, b"\x00\x00")
    voice_pipeline._schedule_training_turn(_settings(), "hello", {}, b"")
    await asyncio.sleep(0)
    assert sent == []
