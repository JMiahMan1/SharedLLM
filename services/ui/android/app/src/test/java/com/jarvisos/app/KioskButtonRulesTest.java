package com.jarvisos.app;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertNull;
import static org.junit.Assert.assertTrue;

import org.junit.Test;

/**
 * Pure-Java kiosk button rules: unit-tested on the host with no
 * {@code android.*} dependencies.
 */
public class KioskButtonRulesTest {

    private static final long T0 = 10_000L;

    private KioskButtonRules rules() {
        return new KioskButtonRules();
    }

    @Test
    public void single_volume_up_short_press_steps_up() {
        KioskButtonRules r = rules();
        assertEquals(KioskButtonRules.Action.NONE,
                r.onKey(KioskButtonRules.KEYCODE_VOLUME_UP, true, 0, T0));
        assertEquals(KioskButtonRules.Action.VOLUME_UP,
                r.onKey(KioskButtonRules.KEYCODE_VOLUME_UP, false, 0, T0 + 300));
    }

    @Test
    public void single_volume_down_short_press_steps_down() {
        KioskButtonRules r = rules();
        assertEquals(KioskButtonRules.Action.NONE,
                r.onKey(KioskButtonRules.KEYCODE_VOLUME_DOWN, true, 0, T0));
        assertEquals(KioskButtonRules.Action.VOLUME_DOWN,
                r.onKey(KioskButtonRules.KEYCODE_VOLUME_DOWN, false, 0, T0 + 300));
    }

    @Test
    public void volume_key_repeat_ramps_volume() {
        KioskButtonRules r = rules();
        assertEquals(KioskButtonRules.Action.NONE,
                r.onKey(KioskButtonRules.KEYCODE_VOLUME_UP, true, 0, T0));
        // A repeat while a single volume key is held returns the volume action so
        // holding Volume Up/Down smoothly ramps (M-4).
        assertEquals(KioskButtonRules.Action.VOLUME_UP,
                r.onKey(KioskButtonRules.KEYCODE_VOLUME_UP, true, 1, T0 + 100));
        assertEquals(KioskButtonRules.Action.VOLUME_UP,
                r.onKey(KioskButtonRules.KEYCODE_VOLUME_UP, true, 2, T0 + 200));
        // Hold measured from the original down: still a short press on release.
        assertEquals(KioskButtonRules.Action.VOLUME_UP,
                r.onKey(KioskButtonRules.KEYCODE_VOLUME_UP, false, 0, T0 + 300));
    }

    @Test
    public void volume_key_repeat_during_chord_is_ignored() {
        KioskButtonRules r = rules();
        assertEquals(KioskButtonRules.Action.NONE,
                r.onKey(KioskButtonRules.KEYCODE_VOLUME_UP, true, 0, T0));
        assertEquals(KioskButtonRules.Action.NONE,
                r.onKey(KioskButtonRules.KEYCODE_VOLUME_DOWN, true, 0, T0 + 100));
        // Repeat while both volume keys are down: ignored, combo detection intact.
        assertEquals(KioskButtonRules.Action.NONE,
                r.onKey(KioskButtonRules.KEYCODE_VOLUME_UP, true, 1, T0 + 200));
    }

    @Test
    public void long_held_volume_key_repeats_ramp() {
        KioskButtonRules r = rules();
        assertEquals(KioskButtonRules.Action.NONE,
                r.onKey(KioskButtonRules.KEYCODE_VOLUME_DOWN, true, 0, T0));
        // Repeats during a long hold keep stepping down.
        assertEquals(KioskButtonRules.Action.VOLUME_DOWN,
                r.onKey(KioskButtonRules.KEYCODE_VOLUME_DOWN, true, 1, T0 + 1200));
        assertEquals(KioskButtonRules.Action.VOLUME_DOWN,
                r.onKey(KioskButtonRules.KEYCODE_VOLUME_DOWN, true, 2, T0 + 1300));
        // Release after a long hold steps nothing (already stepped on repeats).
        assertEquals(KioskButtonRules.Action.NONE,
                r.onKey(KioskButtonRules.KEYCODE_VOLUME_DOWN, false, 0, T0 + 1500));
    }

    @Test
    public void long_press_does_not_step() {
        KioskButtonRules r = rules();
        assertEquals(KioskButtonRules.Action.NONE,
                r.onKey(KioskButtonRules.KEYCODE_VOLUME_UP, true, 0, T0));
        assertEquals(KioskButtonRules.Action.NONE,
                r.onKey(KioskButtonRules.KEYCODE_VOLUME_UP, false, 0, T0 + 1500));
    }

    @Test
    public void vol_plus_and_minus_chord_under_400ms_is_action_press() {
        KioskButtonRules r = rules();
        assertEquals(KioskButtonRules.Action.NONE,
                r.onKey(KioskButtonRules.KEYCODE_VOLUME_UP, true, 0, T0));
        assertEquals(KioskButtonRules.Action.NONE,
                r.onKey(KioskButtonRules.KEYCODE_VOLUME_DOWN, true, 0, T0 + 100));
        // First release: other still down -> NONE (chord in progress).
        assertEquals(KioskButtonRules.Action.NONE,
                r.onKey(KioskButtonRules.KEYCODE_VOLUME_UP, false, 0, T0 + 200));
        // Second release: both short, releases 200ms apart <= CHORD_MS -> ACTION_PRESS.
        assertEquals(KioskButtonRules.Action.ACTION_PRESS,
                r.onKey(KioskButtonRules.KEYCODE_VOLUME_DOWN, false, 0, T0 + 300));
    }

    @Test
    public void vol_plus_and_minus_hold_over_2000ms_is_pair_combo() {
        KioskButtonRules r = rules();
        assertEquals(KioskButtonRules.Action.NONE,
                r.onKey(KioskButtonRules.KEYCODE_VOLUME_UP, true, 0, T0));
        assertEquals(KioskButtonRules.Action.NONE,
                r.onKey(KioskButtonRules.KEYCODE_VOLUME_DOWN, true, 0, T0));
        // Both held >= COMBO_MS: first release -> PAIR_COMBO.
        assertEquals(KioskButtonRules.Action.PAIR_COMBO,
                r.onKey(KioskButtonRules.KEYCODE_VOLUME_UP, false, 0, T0 + 2500));
    }

    @Test
    public void chord_over_400ms_is_not_action_press() {
        KioskButtonRules r = rules();
        assertEquals(KioskButtonRules.Action.NONE,
                r.onKey(KioskButtonRules.KEYCODE_VOLUME_UP, true, 0, T0));
        assertEquals(KioskButtonRules.Action.NONE,
                r.onKey(KioskButtonRules.KEYCODE_VOLUME_DOWN, true, 0, T0 + 500));
        assertEquals(KioskButtonRules.Action.NONE,
                r.onKey(KioskButtonRules.KEYCODE_VOLUME_UP, false, 0, T0 + 600));
        assertEquals(KioskButtonRules.Action.NONE,
                r.onKey(KioskButtonRules.KEYCODE_VOLUME_DOWN, false, 0, T0 + 1100));
    }

    @Test
    public void mute_key_down_toggles() {
        KioskButtonRules r = rules();
        assertEquals(KioskButtonRules.Action.MUTE_TOGGLE,
                r.onKey(KioskButtonRules.KEYCODE_MUTE, true, 0, T0));
        assertEquals(KioskButtonRules.Action.MUTE_TOGGLE,
                r.onKey(KioskButtonRules.KEYCODE_VOLUME_MUTE, true, 0, T0 + 100));
        assertEquals(KioskButtonRules.Action.NONE,
                r.onKey(KioskButtonRules.KEYCODE_MUTE, false, 0, T0 + 200));
    }

    @Test
    public void parsePrivacyLatch() {
        assertTrue(KioskButtonRules.parsePrivacyLatch("1"));
        assertFalse(KioskButtonRules.parsePrivacyLatch("0"));
        assertNull(KioskButtonRules.parsePrivacyLatch(""));
        assertNull(KioskButtonRules.parsePrivacyLatch("2"));
        assertNull(KioskButtonRules.parsePrivacyLatch(null));
        assertTrue(KioskButtonRules.parsePrivacyLatch(" 1 "));
    }
}
