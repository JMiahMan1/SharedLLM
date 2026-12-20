# When the local AI is down: what still works, and what waits

The thinking brain (the local model running on the household computer) can be
off, asleep, or unreachable. The gateway knows this from its own circuit breaker
and a background probe, and reports it at `GET /api/status/local-ai` — no host
names, no error text, only what is offline and what still works. The web app's
`LocalAIBanner` is a thin informational line fed by that endpoint: it never
disables a user's input, buttons, or fast paths (in the browser, the voice client's UI, or the kiosk).

## The contract

1. **Deterministic fast paths are AI-independent.** Commands the gateway can
   answer without a model run — and answer — whether or not the local AI is
   reachable. They execute before the offline gate in the chat handler
   (`services/gateway/main.py`, `/api/chat` and `/v1/chat/completions` share it):

   - drop-in and Echo Bluetooth control (`fast_drop_in.py`, `fast_echo_bluetooth.py`)
   - watch weather/calendar answers, the time and date, device state questions
   - media: clear play requests, audiobook list/chapter asks, transport commands,
     volume (`fast_media.py`, `fast_volume.py`)
   - read-aloud and Bible study (`fast_read.py`, `fast_bible.py`)
   - garden care reports (`fast_garden.py`)
   - **timers, alarms and reminders** (`fast_timer.py`): "set a timer for 10
     minutes", "set an alarm for 7 am", "wake me in 20 minutes",
     "remind me to stretch in 20 minutes", "pause/stop/cancel the timer",
     "list my timers"
   - **announcements** (`fast_announce.py`): "announce that dinner is ready",
     "announce to the kitchen that ...", "tell everyone ..."
   - lights and the semantic fast path (`fast_lights.py`, `intent_engine.py`)
   - the cached weather answer

   Only a phrase that plainly asks for one of these is taken; a sentence asking
   *about* a timer ("how do I set a timer on my phone?") is a question and keeps
   its normal route.

2. **Everything else fails fast, in plain words.** A turn that needs the model
   gets an immediate 503 with the household's offline sentence
   (`local_ai.offline_body`): no retry ladder against a machine that is off, no
   queueing, nothing claimed. The same sentence goes to Ollama-shaped and
   OpenAI-shaped clients, and a typed asker is notified when the AI is back.

3. **Permission and safety rules are untouched.** The fast paths keep the
   caller's own identity and go through the same execution-service calls the UI
   makes, so every rule still applies: whose timers may be managed, who may
   address the whole house, which devices a person may control, cloud-fallback
   allowlists, and the outbound circuit breakers. Nothing that was cloud-only
   becomes local, and no fast path bypasses a permission check.

4. **Queued work waits.** Raven missions and `background: true` service assists
   are still queued during an outage and pick up when the AI returns; the
   status endpoint clears the banner on its own.

## Tests

- `services/gateway/tests/test_fast_path_ai_offline.py`: with the breaker open,
  timers, alarms, reminders, announcements, lights and volume still succeed
  while a general question gets the offline reply, in both API shapes.
- `services/gateway/tests/test_local_ai_outage.py`: the breaker itself — fail
  fast, no leaks, recovery notices, the status endpoint.