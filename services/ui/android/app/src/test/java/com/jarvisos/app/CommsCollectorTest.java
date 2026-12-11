package com.jarvisos.app;

import static org.junit.Assert.assertArrayEquals;
import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertTrue;

import org.junit.Test;

public class CommsCollectorTest {

    @Test
    public void theCursorTakesLaterRowsAndLaterIdsInTheSameMillisecond() {
        // Two rows in one millisecond must not be skipped when a run stops between them.
        assertEquals("date > ? OR (date = ? AND _id > ?)", CommsCollector.after("date", "_id"));
        assertArrayEquals(new String[] {"1700000000000", "1700000000000", "42"},
            CommsCollector.afterArgs(1_700_000_000_000L, 42L));
    }

    @Test
    public void theFirstRunLooksBackAWeekAndLaterRunsStartAtTheCursor() {
        long before = System.currentTimeMillis() - CommsCollector.FIRST_RUN_WINDOW_MS;
        long start = CommsCollector.startFrom(0L);
        assertTrue(start >= before && start <= before + 5_000);
        assertEquals(1_700_000_000_000L, CommsCollector.startFrom(1_700_000_000_000L));
    }

    @Test
    public void directionsReadTheWayTheFeedShowsThem() {
        assertEquals("in", CommsCollector.callDirection(android.provider.CallLog.Calls.INCOMING_TYPE));
        assertEquals("missed", CommsCollector.callDirection(android.provider.CallLog.Calls.MISSED_TYPE));
        assertEquals("unknown", CommsCollector.callDirection(99));
        assertEquals("in", CommsCollector.smsDirection(1));
        assertEquals("out", CommsCollector.smsDirection(2));
        assertEquals("unknown", CommsCollector.smsDirection(0));
    }

    @Test
    public void aGroupMessageNamesEveryoneInIt() {
        org.junit.Assert.assertEquals("", CommsCollector.groupLabel(java.util.Arrays.asList()));
        org.junit.Assert.assertEquals("Mom", CommsCollector.groupLabel(java.util.Arrays.asList("Mom")));
        org.junit.Assert.assertEquals("Mom and Leo", CommsCollector.groupLabel(java.util.Arrays.asList("Mom", "Leo")));
        org.junit.Assert.assertEquals("Mom, Leo and 1 other", CommsCollector.groupLabel(java.util.Arrays.asList("Mom", "Leo", "Taylor")));
        org.junit.Assert.assertEquals("Mom, Leo and 2 others",
                CommsCollector.groupLabel(java.util.Arrays.asList("Mom", "Leo", "Taylor", "+15555550100")));
    }

    // --- cursor safety ---

    private static final long NOW = 1_765_400_000_000L;

    @Test
    public void aCursorInTheFutureGoesBackAWeek() {
        long tomorrow = NOW + 24L * 60 * 60 * 1000;
        assertEquals(NOW - CommsCollector.FIRST_RUN_WINDOW_MS, CommsCollector.healedCursor(tomorrow, false, NOW));
    }

    @Test
    public void anMmsCursorInTheFutureGoesBackAWeekInSeconds() {
        long tomorrowSec = (NOW + 24L * 60 * 60 * 1000) / 1000L;
        assertEquals((NOW - CommsCollector.FIRST_RUN_WINDOW_MS) / 1000L,
                CommsCollector.healedCursor(tomorrowSec, true, NOW));
    }

    @Test
    public void aCursorWithinTheClockSkewIsKept() {
        long soon = NOW + CommsCollector.FUTURE_SKEW_MS;
        assertEquals(soon, CommsCollector.healedCursor(soon, false, NOW));
        assertEquals(NOW - 1000, CommsCollector.healedCursor(NOW - 1000, false, NOW));
        assertEquals(NOW / 1000L, CommsCollector.healedCursor(NOW / 1000L, true, NOW));
    }

    @Test
    public void onlyInboxAndSentAreDelivered() {
        org.junit.Assert.assertTrue(CommsCollector.isDelivered(1));
        org.junit.Assert.assertTrue(CommsCollector.isDelivered(2));
        for (int box : new int[] {0, 3, 4, 5, 6}) {
            org.junit.Assert.assertFalse("box " + box, CommsCollector.isDelivered(box));
        }
    }

    @Test
    public void aReReadOnlyMovesACursorBack() {
        long since = NOW - 30L * 60 * 60 * 1000;
        assertEquals(since, CommsCollector.rewoundCursor(NOW, since, false));
        long older = since - 1000;
        assertEquals(older, CommsCollector.rewoundCursor(older, since, false));
        assertEquals(since / 1000L, CommsCollector.rewoundCursor(NOW / 1000L, since, true));
    }

    @Test
    public void aReReadLeavesANeverRunCursorAlone() {
        assertEquals(0L, CommsCollector.rewoundCursor(0L, NOW, false));
        assertEquals(NOW, CommsCollector.rewoundCursor(NOW, 0L, false));
    }
}
