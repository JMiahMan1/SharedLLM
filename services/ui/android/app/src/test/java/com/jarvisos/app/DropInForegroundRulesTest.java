package com.jarvisos.app;

import static org.junit.Assert.assertEquals;

import org.junit.Test;

/** Pure-Java rules for the drop-in foreground wait (no {@code android.*}). */
public class DropInForegroundRulesTest {

    private static final long WAIT_MS = 5_000L;

    @Test
    public void answersNowWhenAppIsVisible() {
        assertEquals(DropInForegroundRules.Action.ANSWER_NOW,
                DropInForegroundRules.decide(true, 0, WAIT_MS));
        assertEquals(DropInForegroundRules.Action.ANSWER_NOW,
                DropInForegroundRules.decide(true, WAIT_MS + 1, WAIT_MS));
    }

    @Test
    public void waitsWhileForegroundHasNotArrivedYet() {
        assertEquals(DropInForegroundRules.Action.WAIT,
                DropInForegroundRules.decide(false, 0, WAIT_MS));
        assertEquals(DropInForegroundRules.Action.WAIT,
                DropInForegroundRules.decide(false, WAIT_MS - 1, WAIT_MS));
    }

    @Test
    public void ringsWhenForegroundNeverArrivedInTime() {
        assertEquals(DropInForegroundRules.Action.RING_NOW,
                DropInForegroundRules.decide(false, WAIT_MS, WAIT_MS));
        assertEquals(DropInForegroundRules.Action.RING_NOW,
                DropInForegroundRules.decide(false, WAIT_MS + 250, WAIT_MS));
    }
}
