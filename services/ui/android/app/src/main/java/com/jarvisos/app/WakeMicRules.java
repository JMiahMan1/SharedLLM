package com.jarvisos.app;

/**
 * How wake-word listening keeps Bluetooth in media mode. Android is free to
 * route a {@code VOICE_RECOGNITION} capture to the headset's microphone, and
 * doing so can switch the link from A2DP to the call profile (HFP/SCO). With a
 * phone player paused or playing, that takes the music's route away: silence,
 * or the phone speaker. The service therefore pins its recorder to the phone's
 * own microphone and never asks for SCO while it is only listening.
 *
 * <p>Plain Java, JVM-tested: {@link AssistService} applies these decisions.
 */
public final class WakeMicRules {

    private WakeMicRules() {}

    /** Media paused less than this long ago may still be resumed by the person. */
    public static final long RECENT_MEDIA_MS = 120_000L;
    /** Do not restart the recorder in a loop when Android keeps choosing the same input. */
    public static final long RESTART_COOLDOWN_MS = 5_000L;

    // AudioDeviceInfo's constants, repeated here so this class stays plain Java.
    public static final int TYPE_BUILTIN_MIC = 15;
    public static final int TYPE_BLUETOOTH_SCO = 7;
    public static final int TYPE_BLE_HEADSET = 26;
    public static final int TYPE_BLE_SPEAKER = 27;

    /** Pin capture to the phone's mic whenever the device has one. */
    public static boolean shouldPinBuiltinMic(boolean builtinMicAvailable) {
        return builtinMicAvailable;
    }

    /** Any input that lives on the Bluetooth link: using it can take A2DP away. */
    public static boolean isBluetoothInput(int type) {
        return type == TYPE_BLUETOOTH_SCO
                || type == TYPE_BLE_HEADSET
                || type == TYPE_BLE_SPEAKER;
    }

    /**
     * The recorder ended up on a Bluetooth microphone while media is playing,
     * or was paused a moment ago. Stop it and reopen on the phone mic rather
     * than let the link stay in the call profile.
     */
    public static boolean shouldRestartOnBuiltin(int routedType, boolean builtinMicAvailable,
                                                 boolean mediaActiveOrRecentlyPaused) {
        return builtinMicAvailable && mediaActiveOrRecentlyPaused && isBluetoothInput(routedType);
    }

    /** Whether the phone player was playing or paused too recently to ignore its route. */
    public static boolean mediaIsRecent(boolean musicActive, long lastMediaAt, long now) {
        if (musicActive) return true;
        if (lastMediaAt <= 0 || now < lastMediaAt) return false;
        return now - lastMediaAt < RECENT_MEDIA_MS;
    }

    /** A device callback can arrive in bursts; one restart per cooldown is enough. */
    public static boolean mayRestartAgain(long lastRestartAt, long now) {
        return lastRestartAt <= 0 || now < lastRestartAt
                || now - lastRestartAt >= RESTART_COOLDOWN_MS;
    }

    /**
     * A capture is over. If the call profile appeared while this listener was
     * recording (not before), and no other app is recording now, put Android
     * back to normal and drop SCO. The service never starts SCO while merely
     * listening, so this is the safety net for a route Android chose itself.
     */
    public static boolean shouldReleaseCallProfile(boolean communicationMode, boolean scoOn,
                                                   boolean profileAppearedWhileListening,
                                                   boolean anotherRecorderActive) {
        return (communicationMode || scoOn)
                && profileAppearedWhileListening
                && !anotherRecorderActive;
    }

    /** A short name for the diagnostics line. */
    public static String inputTypeName(int type) {
        switch (type) {
            case TYPE_BUILTIN_MIC:
                return "builtinMic";
            case TYPE_BLUETOOTH_SCO:
                return "bluetoothSco";
            case TYPE_BLE_HEADSET:
                return "bleHeadset";
            case TYPE_BLE_SPEAKER:
                return "bleSpeaker";
            default:
                return type <= 0 ? "none" : "type" + type;
        }
    }
}
