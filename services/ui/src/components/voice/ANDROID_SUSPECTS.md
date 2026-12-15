# Android voice assistant suspects

This file records source-review findings only. The Android code could not be compiled or exercised here because no JDK is available. No Java source was changed.

## Likely: Stop talking can leave wake mode stuck in speaking

- **File and lines:** `services/ui/android/app/src/main/java/com/jarvisos/app/AssistService.java:253-265`, with the resulting speaker wait at lines 448-462 and capture-state handling at lines 971-999.
- **What goes wrong:** `ACTION_STOP_SPEAKING` stops the player, clears `sentences`, sets `streamDone` to false, and notifies the speaker. When `wakeMode` is true it does not stop the service, call `beginTurn()`, or change the assistant state. The speaker can therefore wait with an empty queue and `streamDone == false`, while capture remains in `STATE_SPEAKING` instead of returning to ordinary listening.
- **How a user would see it:** In hands-free wake mode, tap Stop talking during an answer. The overlay or service can remain in the speaking state and fail to start a normal next listening turn until the user barges in or closes the assistant.
- **Certainty:** Likely. The state transitions and empty-queue wait support this path directly in source, but it was not reproduced on an Android device in this environment.
