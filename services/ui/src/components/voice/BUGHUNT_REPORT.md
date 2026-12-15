# Voice bug hunt report

The review covered the Ask Jarvis overlay, its browser voice hook, the shared assistant plugin, adjacent tests, and the two Android bridge files. Each TypeScript fix below has a regression test that failed before the production change and passed afterward. Each fix is in its own commit.

## Fixed bugs

### 1. `voice: stop talking no longer restarts native audio`

Commit: `3a80ba509`

Reproduction: On Android, start an answer and tap Stop talking while the native `playAudio` call is pending. If that call rejected after the stop, the plugin fell back to WebView playback and restarted the answer that had just been silenced.

### 2. `voice: stopping an answer releases its audio URL`

Commit: `346ebbd76`

Reproduction: In a browser, start an answer and stop it before the clip ends or errors. Pausing fired neither event, so the clip's object URL was never revoked and repeated answers retained those resources.

### 3. `voice: closing voice mode releases the microphone`

Commit: `75a7ea244`

Reproduction: Open browser voice mode, allow microphone capture, and close it after capture starts. The audio context closed but the obtained media tracks stayed live, leaving the microphone active.

### 4. `voice: quick questions stay active while the new answer loads`

Commit: `c84357168`

Reproduction: Ask a second question before the first streamed request settles. The aborted first request's cleanup set the newer turn to idle and released or rearmed its microphone while the new answer was still loading.

### 5. `voice: an old question cannot overwrite the new reply`

Commit: `fc9b02c6a`

Reproduction: Ask two questions quickly and let the aborted first stream deliver a late reply callback. The old answer was emitted into the current overlay and could overwrite the new question's reply.

### 6. `voice: screen readers can announce the first answer`

Commit: `2293e5ce1`

Reproduction: Open the overlay with a screen reader and submit a question. The polite live region was mounted only when the first answer text arrived, so that initial insertion was not reliably announced.

### 7. `voice: opening the sheet moves keyboard focus inside`

Commit: `7ecb37097`

Reproduction: Focus the Ask Jarvis opener with a keyboard and open the sheet. Focus stayed on the control behind the modal instead of moving to Close, and closing did not restore focus to the opener.

### 8. `voice: continuous dictation keeps the earlier words`

Commit: `d406604f0`

Reproduction: Dictate multiple phrases with continuous browser speech recognition. Once `resultIndex` advanced, rebuilding from only that index replaced the transcript with the newest phrase and discarded earlier finalized words.

### 9. `voice: closing during mic permission cannot reopen capture`

Commit: `2c1f51ffa`

Reproduction: Open browser voice mode and close it while the microphone permission promise is pending, then grant permission. The late stream started visualization and retained a live microphone even though voice mode had closed.

### 10. `voice: a new take keeps its microphone after old transcription`

Commit: `32f6373c9`

Reproduction: Start a second take while the first take's transcription is still pending. The first take's cleanup stopped the replacement stream's tracks and changed its state to idle, interrupting the new recording.

### 11. `voice: multiplication stays visible in answers`

Commit: `6d3dcb4f5`

Reproduction: Ask for an answer containing `2*3*4` or `2 * 3 * 4`. The display cleanup treated the multiplication signs as italic Markdown delimiters and showed `234` or text with missing operators.

### 12. `voice: a new question stops the old answer audio`

Commit: `8d41fea6e`

Reproduction: Type a new question while the previous answer is playing. The old clip continued underneath the new reply because the replacement turn reset its queue without stopping current playback.

## Suspicions checked and found not to be bugs

- Overlay event listeners are registered before the assistant starts, and late listener handles are removed when the sheet closes; no surviving listener was found on that path.
- Switching to typing stops the active assistant before accepting text input, so the ordinary typing path does not leave voice capture running.
- The overlay's primary button and text input have state-appropriate accessible names; their naming did not reproduce the suspected missing-label bug.
- Heard and said text use their respective transcript and reply events and pass through display cleanup; the fields were not swapped.
- Normal audio `ended` and `error` settlement already revoked browser object URLs. The missing settlement path was specifically stop or play rejection, fixed above.
- Ordered speech already prefetches synthesis in parallel while serializing clip playback; the existing three-sentence test confirmed that behavior.
- The host consumes pending and deep-link assistant requests only for an authenticated user; no unauthenticated opening bug was reproduced.
- `JarvisHead` cancels its animation frame on unmount, and reduced-motion rendering uses the static initial tick; no animation leak was found.
- `jarvisFace` clamps its visual values and provides labels for its states; the suspected invalid face values were not reproduced.
- Display cleanup already preserves ordinary text, code spans, and actual Markdown emphasis in the adjacent tests. Multiplication was the demonstrated exception, fixed above.
- The browser voice hook is not currently imported by another production module, but it is explicitly in scope; its resource and transcription bugs were still real in its public API and were fixed rather than dismissing it as dead code.
- Android's duplicate `wakeArbitrator.start()` calls in `AssistService.java:590-591` are redundant, not a demonstrated failure: `WakeArbitrator.start()` at lines 154-159 is synchronized and returns immediately when already running.
- Android's `afterAnswer()` follow-up-window branch at lines 497-503 is not currently reachable because `followUpWindowMs` is initialized to zero at line 232 and has no other assignment; it was not reported as an active user bug.
- Static `AssistService.stop` changes state without an immediate emission, but `onDestroy` emits idle at line 306; no stuck state was established on that path.
- `JarvisAssistPlugin.stopAudio` stops the same player used by `playAudio` and resolves its call; no additional bridge playback bug was established.

## Areas with no confirmed real bug

No real bug was confirmed in `VoiceAssistantHost.tsx`, `jarvisFace.ts`, or `JarvisHead.tsx`. Their existing tests and the final scoped suite pass unchanged apart from the regression coverage added elsewhere.

The Android source-only suspect is documented separately in `ANDROID_SUSPECTS.md`. No Java file was changed, and no Android runtime claim is made because this environment has no JDK.
