async def _speak_on_alpaca(text: str, voice: str, **extra) -> bytes | None:
    """``text`` (already worded for speech) spoken by alpaca's audio server in ``voice``
    (Kokoro, a blend or ``piper:<name>``), or None (with a warning) when it cannot."""
    import base64

    import aiohttp

    if len(text) > GPU_MAX_CHARS:
        return None
    SPEECH_HEALTH.set_url(speech_server())
    if SPEECH_HEALTH.is_down():
        log.error("[tts] alpaca's audio server is down; speaking here once", exc_info=False)
        return None
    body = {"text": text, "voice": voice, "normalize": False, **extra}
    timeout = aiohttp.ClientTimeout(total=GPU_TIMEOUT_S, sock_connect=SPEECH_HEALTH.settings.connect_timeout)
    try:
        async with aiohttp.ClientSession(timeout=timeout) as client, \
                client.post(f"{speech_server()}/api/tts", json=body) as resp:
            data = await resp.json(content_type=None)
            status = resp.status
    except (aiohttp.ClientError, TimeoutError, ValueError) as exc:
        if SPEECH_HEALTH.record_failure(exc):
            return None  # logged once by the breaker; this and later replies are spoken here
        log.warning("[tts] alpaca's audio server did not speak (%s); speaking here", exc or type(exc).__name__)
        return None
    SPEECH_HEALTH.record_success()
    audio = data.get("audio_b64") if isinstance(data, dict) else None
    if status != 200 or not audio:
        detail = data.get("error") if isinstance(data, dict) else data
        log.warning("[tts] alpaca's audio server refused (%s: %s); speaking here", status, detail)
        return None
    return base64.b64decode(audio)