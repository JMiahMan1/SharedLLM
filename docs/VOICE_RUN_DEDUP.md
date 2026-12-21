# Voice runs answer once (run IDs, dedup, retries)

Jarvis used to repeat himself: a repeated wake trigger, an inference retry, or
an answer that was cleaned after its first sentences went out could make the
same words play twice. This document describes how a voice run is named, what
each layer deduplicates, and the guarantees the pipeline now makes.

The moving parts are the hub-side pipeline
(`services/homehub/voice_pipeline.py`), the gateway speech relay
(`services/gateway/main.py`, `_speech_stream_gen`), and the sentence splitter
(`services/gateway/speech_stream.py`, `SpeechGate` and `speech_rest`).

## The run ID

Every voice run on a hub gets a short ID (`Run.id`, eight hex characters from
`secrets.token_hex(4)`) the moment its node sends a start event. The run ID
travels with the run:

- It names the run in logs, task names (`voice:<node>:<run id>`), and the
  `voice_runs` history record.
- Every chat request the hub sends for that run carries it as
  `voice_context.run_id` (`_context` in the pipeline).

On the gateway, `voice_context.run_id` is the idempotency key. The first
request for a run enqueues a job and the gateway remembers the pairing
(`_run_jobs`, in-process, entries live `_RUN_JOB_TTL_S` = 300 seconds, at most
`_RUN_JOBS_MAX` = 512). A second request carrying the same run ID is not
enqueued again: it joins the job already answering that run and streams the
same job's chunks. A request without a run ID behaves exactly as before -
one request, one job. This is what makes a retried or duplicated request for
one run produce one answer, not two.

## Duplicate triggers on a node

A node that fires a second start for the conversation that is already running
(`conversation_id` matches the active run, which is neither aborted nor
finished) is ignored: the pipeline logs the ignored repeat and answers the
start without disturbing the run under way. When the node expects a UDP audio
port (non-API audio), the hub still opens one - but for a queue it drains and
discards for up to `DUPLICATE_AUDIO_S` = 30 seconds - so the stray audio never
reaches the running run as a second question. A start for a *different*
conversation still replaces the running run as before (cancel, new run).

The node protocol itself carries no run ID (the ESPHome voice-assistant events
name a conversation, not a run), so the guarantee is: one active run per
conversation per node, repeats ignored at the start event.

## Sentence dedup: the three layers

Sentences stream from the model through the gateway to the hub, which speaks
them as they arrive. The same sentence can arrive more than once when the
model call is retried mid-stream or a chunk is re-sent. Three layers each drop
a duplicate:

1. **The gate** (`SpeechGate._emitted` in `services/gateway/speech_stream.py`).
   The gate emits a sentence only if its words have not been emitted before in
   this job. An inference retry (`begin_turn` per attempt in the orchestrator's
   retry loop) that re-streams an earlier attempt's sentences emits them once,
   not twice. The gate is created once per inference call and survives the
   retries inside it.
2. **The relay** (`relayed` set in `_speech_stream_gen`,
   `services/gateway/main.py`). A cleaned, lowercased sentence that was
   already relayed for this job is not relayed again. This catches duplicates
   that reach the relay from anywhere, not just the gate.
3. **The hub** (`said` set in `read_speech_stream`,
   `services/homehub/voice_pipeline.py`). An identical speech line (compared
   ignoring case and punctuation) in one stream is spoken once. This also
   protects against an older gateway that repeats itself.

## The rest of the answer (`speech_rest`)

The gateway streams sentences as they are produced, then sends a done chunk
whose `speech_rest` is what is left to say after everything already spoken.
The hub speaks that rest after the streamed sentences. Getting the rest right
is what stops the "sentences, then the whole answer again" repetition.

`speech_rest(reply, spoken)` (`services/gateway/speech_stream.py`) now
compares the final reply against **everything said in the job**, in order:

- Nothing spoken yet (device commands, for example): the whole reply is the
  rest, as before.
- The reply starts with the spoken words, word for word: the remainder after
  the last spoken word is the rest, as before.
- The reply restates something said earlier (a later turn summarising an
  earlier one, an answer cleaned after its sentences went out): the longest
  run of reply words that appears in the spoken words is found; if it is at
  least four words long, the rest is what follows it. A short shared run (a
  couple of common words) is not enough to chop an answer.
- Nothing of the reply matches what was said: the whole reply is the rest.
  This preserves the long-standing rule that a replaced answer is still
  delivered in full ("saying something twice beats leaving the answer out") -
  but only when there is no evidence any of it was already said.

The relay no longer forgets earlier sentences at a `speech_turn` marker:
everything said in the job counts toward the rest (`all_spoken`), so a
multi-turn answer that restates an earlier turn rests against all of it.

The hub adds its own guard for older gateways: before speaking a rest,
`_finish_streamed_reply` checks it against the sentences this speaker was
already given (`_StreamSpeaker.spoken_texts`). A rest that is entirely among
them - the old gateway's "whole reply as rest" fallback after streamed
sentences - is not spoken again. A rest carrying new words is still spoken.

## Retries, aborts, timeouts, reconnects

- **Inference retry.** The gate and the relay dedup as above, so a retry that
  re-streams earlier content adds nothing audible. The run continues on the
  same job; the done chunk rests against every sentence the job ever said.
- **Abort / node stop / new run.** Cancelling a run cancels the pipeline task;
  the speaker's `abort()` stops hold music, cancels the synthesis worker,
  **drains its queued sentences** (nothing left in the queue is synthesized or
  appended to the clip stream), and closes the clip stream, so no queued
  audio plays after a run ends.
- **Timeout / stream failure.** A sentence already spoken is not unspoken,
  but a failed run never replays a completed reply: the ask-later line is a
  fresh short phrase, and the whole-clip fallback path only runs when nothing
  was streamed (`speaker.sentences` and `speaker.held` empty).
- **Reconnect.** A node that reconnects mid-run cancels the run under way and
  the clip stream closes with it (queued audio dropped as above). The node
  never receives a second playback of a completed reply.

## What did not change

- Barge-in (the node stopping a run by speaking/stopping), the follow-up
  listening windows, hold lines, hold music, whisper mode, the ask-later line,
  the whole-clip fallback for nodes without streaming, and the TTS stream URL
  contract are all untouched.
- Clients and satellites that do not send a run ID see identical behaviour:
  no run ID means no joining, exactly one job per request as before.
- The gateway still emits `speech_turn` markers (other consumers may use
  them); the relay simply ignores them for rest computation.

## Known limits

- The node protocol carries no run ID, so duplicate-trigger audio on the API
  audio path still reaches the run under way (its events belong to that run);
  the duplicate start is ignored and its audio port drains, but a node that
  keeps streaming into the same connection is still talking to the active run.
- `speech_rest`'s overlap fallback needs at least four shared words to trim;
  below that the whole reply is treated as the rest by design, so a heavily
  reworded final answer can still repeat a few words. The hub's
  already-spoken guard only skips a rest that was said in full.
- The orchestrator's inference-retry backoff sleeps are long enough that the
  retry behaviour is covered by unit tests at the gate and relay levels
  rather than an end-to-end timing test.

## Tests

- `services/gateway/tests/test_speech_stream.py` - gate dedup across a retry,
  relay dedup and all-turn rest, `speech_rest` overlap/trim/prefix/fallback
  cases, and one-run-one-job idempotency for repeated requests.
- `services/homehub/tests/test_voice_streaming.py` - duplicate sentences in a
  stream, the old-gateway whole-rest guard (said and not-said-again cases),
  run ID in the voice context, ignored duplicate trigger, replaced run for a
  different conversation, and abort draining queued sentences.
- `services/homehub/tests/test_voice_pipeline.py` and the existing streaming
  tests cover the unchanged lifecycle (hold music, barge-in, fallbacks).
