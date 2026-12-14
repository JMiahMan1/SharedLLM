package com.jarvisos.app;

import java.util.Collections;
import java.util.List;

/**
 * Pure-Java kiosk hardware button state machine, porting {@code hassmic/buttons.c}
 * and crown {@code board.c} {@code action_combo=1}.
 *
 * <p>Zero {@code android.*} imports: key codes are passed as plain {@code int}
 * constants and the class is unit-testable on the host.
 *
 * <ul>
 *   <li>{@link #KEYCODE_VOLUME_UP} (24) / {@link #KEYCODE_VOLUME_DOWN} (25):
 *       short press (&lt; 1000 ms) steps volume up/down on release; repeats
 *       ({@code repeatCount > 0}) are ignored.</li>
 *   <li>Both Vol+ and Vol- pressed and released within 400 ms (CHORD_MS), each
 *       &lt; 1000 ms -> {@link Action#ACTION_PRESS} (Echo Show 8 has no
 *       dedicated Action button).</li>
 *   <li>Both Vol+ and Vol- held &gt;= 2000 ms (COMBO_MS) ->
 *       {@link Action#PAIR_COMBO}.</li>
 *   <li>Mute key down -> {@link Action#MUTE_TOGGLE}.</li>
 * </ul>
 */
public final class KioskButtonRules {

    /* ---- plain int key codes (no android.view.KeyEvent import) ---- */
    /** {@value} */
    public static final int KEYCODE_VOLUME_UP = 24;
    /** {@value} */
    public static final int KEYCODE_VOLUME_DOWN = 25;
    /** {@value} */
    public static final int KEYCODE_MUTE = 91;
    /** {@value} */
    public static final int KEYCODE_VOLUME_MUTE = 164;
    /** {@value} */
    public static final int KEYCODE_HEADSETHOOK = 79;

    /* ---- timing thresholds (ms) ---- */
    /** A press shorter than this counts as a short press (step). */
    private static final long SHORT_PRESS_MS = 1000;
    /** Both volume keys must be pressed and released within this window for ACTION_PRESS. */
    public static final long CHORD_MS = 400;
    /** Both volume keys held this long triggers PAIR_COMBO. */
    public static final long COMBO_MS = 2000;

    private boolean upDown;
    private boolean downDown;
    private long upDownTime;
    private long downDownTime;
    /** Both volume keys currently down (a chord session is in progress). */
    private boolean chordActive;
    /** PAIR_COMBO already reported for this chord session. */
    private boolean comboReported;
    /** Monotonic time the most recent volume key was released. */
    private long lastVolReleaseTime;

    public KioskButtonRules() {}

    /** One hardware action the state machine can produce. */
    public enum Action {
        /** Nothing to do. */
        NONE,
        /** Volume up step. */
        VOLUME_UP,
        /** Volume down step. */
        VOLUME_DOWN,
        /** Short Vol+ + Vol- chord: action press. */
        ACTION_PRESS,
        /** Long Vol+ + Vol- hold: pair combo. */
        PAIR_COMBO,
        /** Mute toggle. */
        MUTE_TOGGLE,
    }

    /**
     * Feed one hardware key event into the state machine.
     *
     * @param keyCode      one of the {@code KEYCODE_*} constants above
     * @param isDown       {@code true} on key down, {@code false} on key up
     * @param repeatCount  Android key repeat count; {@code > 0} means the key is
     *                     held. A single held volume key (not in a Vol+/Vol- pair
     *                     chord) keeps returning its volume action so holding
     *                     Volume Up/Down smoothly ramps instead of being swallowed
     *                     (M-4). Repeats during a chord are ignored so combo
     *                     detection is not disturbed.
     * @param nowMs        monotonic time in milliseconds
     * @return the action to take, or {@link Action#NONE}
     */
    public Action onKey(int keyCode, boolean isDown, int repeatCount, long nowMs) {
        // Mute keys toggle immediately on down.
        if (keyCode == KEYCODE_MUTE || keyCode == KEYCODE_VOLUME_MUTE) {
            return isDown ? Action.MUTE_TOGGLE : Action.NONE;
        }

        boolean isVolumeUp;
        if (keyCode == KEYCODE_VOLUME_UP) {
            isVolumeUp = true;
        } else if (keyCode == KEYCODE_VOLUME_DOWN) {
            isVolumeUp = false;
        } else {
            return Action.NONE;
        }

        // Key repeats: a single held volume key ramps on every repeat; during a
        // Vol+/Vol- chord repeats are ignored so combo detection is not disturbed.
        if (repeatCount > 0) {
            if (chordActive) return Action.NONE;
            return isVolumeUp ? Action.VOLUME_UP : Action.VOLUME_DOWN;
        }

        boolean myDown;
        long myDownTime;
        boolean otherDown;
        long otherDownTime;

        if (keyCode == KEYCODE_VOLUME_UP) {
            myDown = upDown;
            myDownTime = upDownTime;
            otherDown = downDown;
            otherDownTime = downDownTime;
            if (isDown) {
                upDown = true;
                upDownTime = nowMs;
                if (downDown) {
                    chordActive = true;
                    comboReported = false;
                }
                return Action.NONE;
            } else {
                upDown = false;
            }
        } else {
            myDown = downDown;
            myDownTime = downDownTime;
            otherDown = upDown;
            otherDownTime = upDownTime;
            if (isDown) {
                downDown = true;
                downDownTime = nowMs;
                if (upDown) {
                    chordActive = true;
                    comboReported = false;
                }
                return Action.NONE;
            } else {
                downDown = false;
            }
        }

        // ---- key up ----
        // Gap since the previous volume release (captured before we overwrite it).
        long releaseGap = nowMs - lastVolReleaseTime;
        lastVolReleaseTime = nowMs;
        long hold = nowMs - myDownTime;

        if (chordActive) {
            long otherHold = nowMs - otherDownTime;
            boolean bothLong = hold >= COMBO_MS && otherHold >= COMBO_MS;
            if (bothLong && !comboReported) {
                comboReported = true;
                chordActive = false;
                return Action.PAIR_COMBO;
            }
            if (!otherDown) {
                // Second release of the pair: check ACTION_PRESS.
                boolean myShort = hold < SHORT_PRESS_MS;
                boolean otherShort = otherHold < SHORT_PRESS_MS;
                if (myShort && otherShort && releaseGap <= CHORD_MS) {
                    chordActive = false;
                    return Action.ACTION_PRESS;
                }
                chordActive = false;
                return Action.NONE;
            }
            // First release: other key still down; keep the chord session open.
            return Action.NONE;
        }

        // Single volume key release.
        if (hold < SHORT_PRESS_MS) {
            return isVolumeUp ? Action.VOLUME_UP : Action.VOLUME_DOWN;
        }
        return Action.NONE;
    }

    /**
     * Parse the privacy-mic sysfs latch content.
     *
     * @param sysfsContent file content, e.g. {@code "1"} or {@code "0"}
     * @return {@code true} when muted ("1"), {@code false} when unmuted ("0"),
     *         {@code null} when the content is unrecognized
     */
    public static Boolean parsePrivacyLatch(String sysfsContent) {
        if (sysfsContent == null) return null;
        String s = sysfsContent.trim();
        if ("1".equals(s)) return true;
        if ("0".equals(s)) return false;
        return null;
    }

    /** A single-action list for callers that want a {@link List}. */
    public List<Action> asList(Action a) {
        return a == Action.NONE ? Collections.emptyList() : Collections.singletonList(a);
    }
}
