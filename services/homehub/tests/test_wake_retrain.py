from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from services.homehub import voice_pipeline, wake_retrain
from services.homehub.tests.test_voice_pipeline import (
    URL,
    Backends,
    FakeSTT,
    VoiceClient,
    _silence,
    _tone,
    make_driver,
    run_turn,
    speak_to,
)


@pytest.fixture(autouse=True)
def settings_from_the_test(monkeypatch):
    monkeypatch.setattr(voice_pipeline, "current_settings", voice_pipeline.VoiceSettings.from_env)


@pytest.fixture(autouse=True)
def loudness_alone(monkeypatch):
    monkeypatch.setattr(voice_pipeline, "speech_classifier", lambda _engine, _mode: None)


@pytest.fixture(autouse=True)
def _clean_retrain_sessions():
    wake_retrain._sessions.clear()
    yield
    for s in list(wake_retrain._sessions.values()):
        task = getattr(s, "task", None)
        if task is not None and not task.done():
            task.cancel()
    wake_retrain._sessions.clear()


@pytest.fixture
def env(monkeypatch):
    for k, v in {
        "HOMEHUB_VOICE_STT": "127.0.0.1:10310",
        "HOMEHUB_VOICE_JARVIS_URL": "http://jarvis.example.com",
        "HOMEHUB_EXTERNAL_URL": "http://hub.example.com:8123",
        "INTERNAL_SECRET": "test-secret",
    }.items():
        monkeypatch.setenv(k, v)
    for k in (
        "HOMEHUB_VOICE_MAX_S",
        "HOMEHUB_VOICE_NO_SPEECH_S",
        "HOMEHUB_VOICE_JARVIS_TIMEOUT_S",
        "HOMEHUB_VOICE_CONTINUE",
        "HOMEHUB_VOICE_STT_TIMEOUT_S",
    ):
        monkeypatch.delenv(k, raising=False)
    from services.homehub.drivers import esphome

    monkeypatch.setattr(esphome, "RECONNECT_DELAYS", (0,))
    monkeypatch.setattr(voice_pipeline, "STREAM_CHUNK", 4096)
    VoiceClient.instances.clear()


def _retrain_settings(**overrides):
    # current_settings() is monkeypatched to VoiceSettings.from_env by the autouse fixture;
    # keep the jarvis URL/secret so the save path is configured.
    base = voice_pipeline.VoiceSettings.from_env()
    for k, v in overrides.items():
        setattr(base, k, v)
    return base


async def _start_and_get_run(drv, client, *, wake="Hey Jarvis"):
    # The session loop calls start_conversation which announces and sets _pending.
    # The fake client records the announcement; the "node" then starts a real run.
    deadline = asyncio.get_running_loop().time() + 2.0
    while drv.voice._pending is None and asyncio.get_running_loop().time() < deadline:
        await asyncio.sleep(0)
    assert drv.voice._pending is not None, f"session never prompted: {wake_retrain.status_for(drv.entry.entry_id)}"
    port = await client.handlers["start"]("conv-retrain", 0, SimpleNamespace(volume_multiplier=1.0), wake)
    assert port == 0
    return drv.voice._task


@pytest.mark.asyncio
async def test_retrain_saves_raw_audio_and_never_routes_to_llm(env, monkeypatch):
    monkeypatch.setenv("INTERNAL_SECRET", "test-secret")
    hub, drv = make_driver()
    await drv.async_setup()
    client = drv._client
    be = Backends(reply="should never be used").install(monkeypatch)
    monkeypatch.setattr(wake_retrain, "STYLES", ("normal", "far"))
    monkeypatch.setattr(wake_retrain, "TAKES_PER_STYLE", 1)
    monkeypatch.setattr(wake_retrain, "NEXT_TAKE_DELAY_S", 0)

    saved: list[dict] = []

    async def fake_save(session, ctx, style, pcm):
        saved.append({"person": session.person, "style": style, "pcm": bytes(pcm), "room": ctx.get("area")})

    monkeypatch.setattr(wake_retrain, "_save_take", fake_save)
    scheduled: list[dict] = []
    monkeypatch.setattr(voice_pipeline, "_schedule_training_turn", lambda *a, **k: scheduled.append({"a": a, "k": k}))

    status = wake_retrain.start(hub, drv.entry.entry_id, "robin", requested_by="mom")
    assert status["state"] == "capturing"
    assert status["takes_total"] == 2

    # Take 1 (normal).
    task = await _start_and_get_run(drv, client)
    assert drv.voice._run is not None and drv.voice._run.retrain is True
    await speak_to(client, [_tone(0.8), _silence(0.8)])
    await asyncio.wait_for(task, 5)

    # Session loop should advance and prompt the next take.
    deadline = asyncio.get_running_loop().time() + 2.0
    while len(client.announced) < 2 and asyncio.get_running_loop().time() < deadline:
        await asyncio.sleep(0)
    assert len(saved) == 1
    assert saved[0]["person"] == "robin"
    assert saved[0]["style"] == "normal"
    assert len(saved[0]["pcm"]) > 3200  # real audio bytes, not empty

    # Take 2 (far) completes the session.
    task2 = await _start_and_get_run(drv, client)
    await speak_to(client, [_tone(0.8), _silence(0.8)])
    await asyncio.wait_for(task2, 5)

    deadline = asyncio.get_running_loop().time() + 2.0
    while True:
        s = wake_retrain.status_for(drv.entry.entry_id)
        if s and s["state"] == "complete":
            break
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError(f"session did not complete: {s}")
        await asyncio.sleep(0)

    assert [s["style"] for s in saved] == ["normal", "far"]
    # The LLM was never asked and the negative-training capture was never scheduled.
    assert be.asked == []
    assert scheduled == []
    # Spoken feedback went out through the satellite announcement/start_conversation path.
    assert len(client.announced) >= 2
    final = wake_retrain.status_for(drv.entry.entry_id)
    assert final["takes_done"] == 2
    assert final["takes_total"] == 2
    assert final["state"] == "complete"


@pytest.mark.asyncio
async def test_retrain_cancel_by_voice_word(env, monkeypatch):
    monkeypatch.setenv("INTERNAL_SECRET", "test-secret")
    hub, drv = make_driver()
    await drv.async_setup()
    client = drv._client
    be = Backends(reply="should never be used").install(monkeypatch)
    monkeypatch.setattr(wake_retrain, "STYLES", ("normal",))
    monkeypatch.setattr(wake_retrain, "TAKES_PER_STYLE", 2)
    monkeypatch.setattr(wake_retrain, "NEXT_TAKE_DELAY_S", 0)

    saved: list[dict] = []

    async def fake_save(session, ctx, style, pcm):
        saved.append(style)

    monkeypatch.setattr(wake_retrain, "_save_take", fake_save)
    # STT hears a stop word.
    be.stt = FakeSTT(text="stop")

    wake_retrain.start(hub, drv.entry.entry_id, "robin")
    task = await _start_and_get_run(drv, client)
    await speak_to(client, [_tone(0.8), _silence(0.8)])
    await asyncio.wait_for(task, 5)

    deadline = asyncio.get_running_loop().time() + 2.0
    while True:
        s = wake_retrain.status_for(drv.entry.entry_id)
        if s and s["state"] == "cancelled":
            break
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError(f"session did not cancel: {s}")
        await asyncio.sleep(0)

    assert saved == []
    assert s["detail"] == "stopped by voice"
    assert be.asked == []


@pytest.mark.asyncio
async def test_retrain_cancel_from_settings_cleans_up(env, monkeypatch):
    monkeypatch.setenv("INTERNAL_SECRET", "test-secret")
    hub, drv = make_driver()
    await drv.async_setup()
    client = drv._client
    Backends().install(monkeypatch)
    monkeypatch.setattr(wake_retrain, "STYLES", ("normal",))
    monkeypatch.setattr(wake_retrain, "TAKES_PER_STYLE", 2)
    monkeypatch.setattr(wake_retrain, "NEXT_TAKE_DELAY_S", 0)

    async def fake_save(*_a, **_k):
        return None

    monkeypatch.setattr(wake_retrain, "_save_take", fake_save)
    wake_retrain.start(hub, drv.entry.entry_id, "robin")
    await _start_and_get_run(drv, client)
    # Cancel while the run is waiting for audio.
    out = wake_retrain.cancel(hub, drv.entry.entry_id, by="mom")
    assert out["state"] == "cancelled"
    # The active run is cancelled; the session stays cancelled (no restart).
    await asyncio.sleep(0.05)
    s = wake_retrain.status_for(drv.entry.entry_id)
    assert s["state"] == "cancelled"
    assert drv.voice._run is None or drv.voice._run.retrain is False or drv.voice._task is None


@pytest.mark.asyncio
async def test_retrain_start_rejects_ineligible_and_conflicting(env, monkeypatch):
    monkeypatch.setenv("INTERNAL_SECRET", "test-secret")
    hub, drv = make_driver()
    await drv.async_setup()
    client = drv._client
    Backends().install(monkeypatch)

    # A running conversation blocks start.
    drv.voice._run = voice_pipeline.Run(id="r1", conversation_id="c1", wake_word="hey")
    with pytest.raises(wake_retrain.RetrainError) as err:
        wake_retrain.start(hub, drv.entry.entry_id, "robin")
    assert err.value.status == 409
    drv.voice._run = None

    # No start_conversation feature.
    drv.voice.flags = 0
    with pytest.raises(wake_retrain.RetrainError) as err:
        wake_retrain.start(hub, drv.entry.entry_id, "robin")
    assert err.value.status == 409

    # Unknown satellite.
    with pytest.raises(wake_retrain.RetrainError) as err:
        wake_retrain.start(hub, "missing", "robin")
    assert err.value.status == 404


@pytest.mark.asyncio
async def test_eligible_reports_reason_and_session(env, monkeypatch):
    monkeypatch.setenv("INTERNAL_SECRET", "test-secret")
    hub, drv = make_driver()
    await drv.async_setup()
    client = drv._client
    Backends().install(monkeypatch)

    items = wake_retrain.eligible(hub)
    assert len(items) == 1
    assert items[0]["eligible"] is True
    assert items[0]["reason"] == ""

    # Disconnect makes it ineligible.
    drv.voice.subscribed = False
    drv.voice.client = None
    items = wake_retrain.eligible(hub)
    assert items[0]["eligible"] is False
    assert "not connected" in items[0]["reason"]


@pytest.mark.asyncio
async def test_normal_turn_still_routes_to_llm_with_no_session(env, monkeypatch):
    _hub, drv = make_driver()
    await drv.async_setup()
    client = drv._client
    backends = Backends(reply="It is sunny.").install(monkeypatch)
    scheduled: list[dict] = []
    monkeypatch.setattr(voice_pipeline, "_schedule_training_turn", lambda *a, **k: scheduled.append({"a": a}))

    await run_turn(drv, client, [_tone(0.8), _silence(0.8)])

    assert backends.asked and backends.asked[0][0] == "what's the weather"
    assert backends.spoken == ["It is sunny."]
    assert len(scheduled) == 1
    # No retrain session was created.
    assert wake_retrain.status_for(drv.entry.entry_id) is None
