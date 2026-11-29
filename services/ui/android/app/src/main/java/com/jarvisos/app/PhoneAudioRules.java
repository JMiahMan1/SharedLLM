package com.jarvisos.app;

/**
 * When the phone player must repair Android's audio route, decided without
 * Android so every case is unit-tested on the JVM. A Bluetooth speaker that
 * suspends during a pause leaves the WebView's AudioContext rendering into a
 * dead sink, and a finished call or voice session can leave the phone in
 * communication mode, which sends media to the earpiece and blocks A2DP. The
 * plugin asks these rules what to do; {@code MediaSessionPlugin} applies it.
 */
public final class PhoneAudioRules {

    private PhoneAudioRules() {}

    /** A pause at least this long may have let Android re-route the audio. */
    public static final long REBUILD_AFTER_PAUSE_MS = 3_000L;

    /** Audio focus change names sent to the web player. */
    public static final String FOCUS_GAIN = "gain";
    public static final String FOCUS_LOSS = "loss";
    public static final String FOCUS_LOSS_TRANSIENT = "lossTransient";
    public static final String FOCUS_LOSS_TRANSIENT_CAN_DUCK = "lossTransientCanDuck";
    public static final String FOCUS_GAIN_TRANSIENT = "gainTransient";
    public static final String FOCUS_GAIN_TRANSIENT_MAY_DUCK = "gainTransientMayDuck";
    public static final String FOCUS_UNKNOWN = "unknown";

    // AudioManager's constants, repeated here so this class stays plain Java.
    private static final int AUDIOFOCUS_GAIN = 1;
    private static final int AUDIOFOCUS_GAIN_TRANSIENT = 2;
    private static final int AUDIOFOCUS_GAIN_TRANSIENT_MAY_DUCK = 3;
    private static final int AUDIOFOCUS_LOSS = -1;
    private static final int AUDIOFOCUS_LOSS_TRANSIENT = -2;
    private static final int AUDIOFOCUS_LOSS_TRANSIENT_CAN_DUCK = -3;

    /**
     * Communication mode is a leftover only when no call and no microphone
     * session is running. Resetting it while either is live would cut the call
     * or send the other person's voice to the speaker.
     */
    public static boolean shouldResetCommunicationMode(boolean inCommunication,
                                                       boolean callActive,
                                                       boolean microphoneActive) {
        return inCommunication && !callActive && !microphoneActive;
    }

    /**
     * A long pause may have moved the output (a Bluetooth sink slept, a headset
     * was plugged in), or the route may have changed while paused. Either way
     * the WebView's AudioContext must be recreated rather than merely resumed.
     */
    public static boolean shouldRebuildAudioContext(long pausedForMs, boolean routeChanged) {
        return routeChanged || pausedForMs >= REBUILD_AFTER_PAUSE_MS;
    }

    /** Only a real focus gain is a moment to carry on playing. */
    public static boolean shouldResumeAfterFocus(String event) {
        return FOCUS_GAIN.equals(event);
    }

    /** The name for an {@code AudioManager.OnAudioFocusChangeListener} change. */
    public static String focusEvent(int change) {
        switch (change) {
            case AUDIOFOCUS_GAIN:
                return FOCUS_GAIN;
            case AUDIOFOCUS_LOSS:
                return FOCUS_LOSS;
            case AUDIOFOCUS_LOSS_TRANSIENT:
                return FOCUS_LOSS_TRANSIENT;
            case AUDIOFOCUS_LOSS_TRANSIENT_CAN_DUCK:
                return FOCUS_LOSS_TRANSIENT_CAN_DUCK;
            case AUDIOFOCUS_GAIN_TRANSIENT:
                return FOCUS_GAIN_TRANSIENT;
            case AUDIOFOCUS_GAIN_TRANSIENT_MAY_DUCK:
                return FOCUS_GAIN_TRANSIENT_MAY_DUCK;
            default:
                return FOCUS_UNKNOWN;
        }
    }
}
