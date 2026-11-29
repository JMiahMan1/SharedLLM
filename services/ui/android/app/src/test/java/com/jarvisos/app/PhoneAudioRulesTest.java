package com.jarvisos.app;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;

import org.junit.Test;

public class PhoneAudioRulesTest {

    @Test
    public void communicationModeIsResetOnlyWhenNothingIsUsingTheMicrophone() {
        assertTrue(PhoneAudioRules.shouldResetCommunicationMode(true, false, false));
        // A live call or the assistant recording owns the mode: leave it alone.
        assertFalse(PhoneAudioRules.shouldResetCommunicationMode(true, true, false));
        assertFalse(PhoneAudioRules.shouldResetCommunicationMode(true, false, true));
        // Already normal: nothing to repair.
        assertFalse(PhoneAudioRules.shouldResetCommunicationMode(false, false, false));
    }

    @Test
    public void aLongPauseOrARouteChangeRebuildsTheAudioContext() {
        assertFalse(PhoneAudioRules.shouldRebuildAudioContext(0L, false));
        assertFalse(PhoneAudioRules.shouldRebuildAudioContext(PhoneAudioRules.REBUILD_AFTER_PAUSE_MS - 1, false));
        assertTrue(PhoneAudioRules.shouldRebuildAudioContext(PhoneAudioRules.REBUILD_AFTER_PAUSE_MS, false));
        assertTrue(PhoneAudioRules.shouldRebuildAudioContext(0L, true));
    }

    @Test
    public void focusChangesAreNamedAndOnlyAGainResumes() {
        assertEquals(PhoneAudioRules.FOCUS_GAIN, PhoneAudioRules.focusEvent(1));
        assertEquals(PhoneAudioRules.FOCUS_LOSS, PhoneAudioRules.focusEvent(-1));
        assertEquals(PhoneAudioRules.FOCUS_LOSS_TRANSIENT, PhoneAudioRules.focusEvent(-2));
        assertEquals(PhoneAudioRules.FOCUS_LOSS_TRANSIENT_CAN_DUCK, PhoneAudioRules.focusEvent(-3));
        assertEquals(PhoneAudioRules.FOCUS_UNKNOWN, PhoneAudioRules.focusEvent(99));

        assertTrue(PhoneAudioRules.shouldResumeAfterFocus(PhoneAudioRules.FOCUS_GAIN));
        assertFalse(PhoneAudioRules.shouldResumeAfterFocus(PhoneAudioRules.FOCUS_LOSS));
        assertFalse(PhoneAudioRules.shouldResumeAfterFocus(PhoneAudioRules.FOCUS_LOSS_TRANSIENT));
    }
}
