package com.jarvisos.app;

/**
 * Pure decision for a background drop-in that is waiting for the app to reach
 * the foreground before answering (no {@code android.*} imports).
 *
 * <p>Starting a microphone/phone-call foreground service from the background is
 * refused on Android 14+/target 36, so capture may only start once the Activity
 * is in front. If the page never comes up, the drop-in must ring as an ordinary
 * call instead of starting the service in the background.
 */
final class DropInForegroundRules {

    enum Action {
        /** Declined, ended or replaced by another call: never answer it any more. */
        STOP,
        /** The app is in front: start capture now. */
        ANSWER_NOW,
        /** Not in front yet: keep waiting. */
        WAIT,
        /** The wait is over and the app never came up: ring the call instead. */
        RING_NOW
    }

    private DropInForegroundRules() {}

    static Action decide(boolean stillAnswering, boolean appVisible, long waitedMs, long foregroundWaitMs) {
        if (!stillAnswering) return Action.STOP;
        if (appVisible) return Action.ANSWER_NOW;
        if (waitedMs >= foregroundWaitMs) return Action.RING_NOW;
        return Action.WAIT;
    }
}
