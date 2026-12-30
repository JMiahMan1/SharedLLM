if SPEECH_HEALTH.is_down():
        log.error("[tts] alpaca's audio server is down")
        return None  # the machine is off: speak here at once (logged once when it went down)