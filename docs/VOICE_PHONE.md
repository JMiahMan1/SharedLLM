# The phone as a voice assistant

Jarvis on the phone is a real assistant, not a command box: press the mic (or the
entry point you assigned), speak, hear the answer in your own voice. Everything
runs on the household's own hardware - our STT, our model (alpaca), our TTS - with
no cloud round trip and no subscription.

## Why it is built this way

The 2026 reviews of Siri AI, Gemini for Home and Alexa+ agree on what went wrong
when the big three rebuilt their assistants: simple things got **slower**, they
sometimes **answer with silence**, they get **confused about which device** you
are talking to, and a probabilistic model improvising over a lamp is worse than a
switch. Three rules follow, and they are the design:

1. **Deterministic first, model second.** Household verbs (lights, media, volume,
   timers, weather, "is the garage open") are answered by the gateway's fast paths
   before any model is called. The model does language, not the lamp. The fast
   paths never need the local AI: they still work while it is down (see
   `docs/LOCAL_AI_OUTAGE.md`).
2. **Never silence.** Every turn is acknowledged out loud: "One moment." if the
   answer has not started within 900 ms, "I didn't catch that." on an empty
   recording, "I can't reach the house right now." offline. A spinner is not an
   answer.
3. **The phone knows it is the phone.** The app sends its own device context
   (`source: android`, device name, conversation id). It can never claim to be the
   office Echo, so a timer or a speaker can't land in the wrong room.

## The three verbs

| Route | Does |
|---|---|
| `POST /api/voice/listen` | Base64 WAV in, text out (Whisper through execution). 8 MiB cap. |
| `POST /api/chat` | The existing turn, with `stream: true`, `speech_stream: true` and a phone `voice_context` - the same sentence-by-sentence NDJSON the Echo satellites use. |
| `POST /api/voice/speak` | One sentence of text in, WAV out, in the signed-in person's own voice. |

`services/common/voice_phone.py` decides what a phone may claim: `area`,
`area_id`, `device_name`, `asked`, `extra_system_prompt`, `conversation_id`,
`whispered` - bounded, and never `satellite` or `media_player`, which belong to
the hub's own satellites. Without a signed-in caller it returns nothing.

## On the phone

- `AssistService` (foreground, `microphone`): 16 kHz mono capture, 20 ms frames,
  noise-floor tracking, 200 ms of speech to start, 700 ms of quiet to end, 15 s
  cap. While the answer plays it listens for 250 ms of sustained speech and stops
  speaking if you talk over it (barge-in) - something none of the cloud
  assistants do on a phone.
- `VoiceClient`: listen -> chat (streaming) -> speak per sentence, so the first
  sentence is spoken while the model is still writing the second.
- `AssistPlayer`: `USAGE_ASSISTANT`, takes transient audio focus with ducking, so
  music dips instead of fighting the answer.
- `JarvisAssistPlugin` + `src/plugins/jarvisAssist.ts`: the React side drives it
  and listens for `state`, `level`, `transcript`, `sentence`, `reply`, `error`.

`VoiceTurnRules` and `VoiceWav` are plain Java with no Android imports, so the
turn-taking rules (speech start, end of turn, barge-in, wake-phrase match,
sentence splitting) and the WAV handling are unit-tested on the JVM.

## Entry points

The phone offers several ways in, because no single one works on every phone:

- **Dashboard mic and overlay.** The mic button on the Dashboard opens the voice
  overlay. A turn also restarts listening when the reply ends in a question, so
  follow-ups work.
- **Home-screen widget.** `VoiceAssistWidget` ("Talk to Jarvis") starts a turn
  from the launcher with no app open.
- **Pinned shortcut / assistant activity.** `AssistActivity` handles
  `ACTION_ASSIST`, `ACTION_VOICE_COMMAND`, and
  `ACTION_VOICE_SEARCH_HANDS_FREE`, so headset, car, and assistant gestures can
  open a real turn.
- **System assistant role.** `JarvisVoiceInteractionService` and
  `JarvisVoiceInteractionSessionService` are declared, and `JarvisAssistPlugin`
  can request `android.app.role.RoleManager.ROLE_ASSISTANT` on supported Android
  versions. Long-press-home works when Jarvis holds the assistant role.
- **Quick Settings tile.** `AssistTileService` exposes an "Ask Jarvis" tile.
- **Physical/media buttons.** `AssistEntryRules` treats headset hook and voice
  assist keys as single-press triggers; play/pause and track-skip trigger on a
  double press while the screen is on, so a pocket pause never starts listening.

The rules that decide these routes live in `AssistEntryRules` and are unit
tested.

## Settings

`jarvis_wake_phrase` (default `hey jarvis`) is stored on the device; the overlay's
"Type instead" fallback uses the ordinary chat turn when the microphone is not
available.

## Tests

- `services/common/tests/test_voice_phone.py` - what a phone may and may not claim.
- `services/gateway/tests/test_voice_phone_routes.py` - listen/speak end to end
  with a faked execution service, the identity order, and the refusals.
- `services/ui/android/app/src/test/java/com/jarvisos/app/VoiceTurnRulesTest.java`
  and `VoiceWavTest.java` - the turn-taking and audio-format rules.
- `services/ui/src/plugins/jarvisAssist.test.ts` - the web fallback never throws.

## On-device wake word (shipped)

Continuous on-device wake detection landed with the "full hassmic parity"
commit (`62b9afb43`, 2026-12-13):

- `MicroWakeWordDetector` runs the TFLite microWakeWord model on-device
  (int8/uint8/float32 streaming layouts; model asset
  `app/src/main/assets/wake/hey_jarvis.tflite`, kept uncompressed by
  `build.gradle`; when the asset is missing the detector falls back
  gracefully instead of failing).
- `WakeArbitrator` is a UDP arbitration daemon so the phone, the kiosk
  satellite, and the hub's own wake path do not all answer the same "Hey
  Jarvis": kiosk on UDP 2330 (plaintext JSON), hassmic signed `HMA1` on the
  mesh-key port when provisioned, with a persisted replay counter.
- `WakeMicRules` decides when the mic chain may run (for example it backs off
  while media is recent); `AssistService.startWakeChain` wires it together.
  The older wake extra path (`EXTRA_WAKE` / `wakeMode`,
  `VoiceTurnRules.wake()` / `withoutWake()`) still works.

Still open (tracked in [WAKE_WORD.md](WAKE_WORD.md) and
[PENDING_TASKS.md](PENDING_TASKS.md)): a custom children-hearing "Hey Jarvis"
model — the stock model's recall for children's voices is the known gap — and
training/eval/serving of household clips.
