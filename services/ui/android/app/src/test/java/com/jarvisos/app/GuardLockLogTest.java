package com.jarvisos.app;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertNotNull;
import static org.junit.Assert.assertTrue;

import org.json.JSONArray;
import org.json.JSONObject;
import org.junit.Test;

import java.util.Arrays;

/** The pure half of the phone's lock history: pairing, duration and queueing. */
public class GuardLockLogTest {

    private static final long T0 = 1_700_000_000_000L;

    @Test
    public void aLockStartNamesItsReasonAndSource() throws Exception {
        JSONObject change = GuardLockLog.lockChange(null, true, "bedtime", "clock", "", T0, "lock-1");
        JSONObject state = change.getJSONObject("state");
        JSONArray events = change.getJSONArray("events");

        assertEquals("lock-1", state.getString("id"));
        assertEquals(1, events.length());
        JSONObject started = events.getJSONObject(0);
        assertEquals("lock_started", started.getString("event"));
        assertFalse(started.getString("id").isEmpty());
        JSONObject extra = started.getJSONObject("extra");
        assertEquals("lock-1", extra.getString("lock_id"));
        assertEquals("bedtime", extra.getString("reason"));
        assertEquals("clock", extra.getString("source"));
        assertEquals(GuardLockLog.iso(T0), started.getString("at"));
    }

    @Test
    public void aRestartMidLockKeepsOneOpenLockAndReportsNoNewStart() throws Exception {
        JSONObject first = GuardLockLog.lockChange(null, true, "limit", "server", "", T0, "lock-1");
        JSONObject open = first.getJSONObject("state");

        // The process died and starts again: the same lock is still in force.
        JSONObject again = GuardLockLog.lockChange(open, true, "limit", "server", "", T0 + 60_000, "lock-2");
        assertEquals("lock-1", again.getJSONObject("state").getString("id"));
        assertEquals(0, again.getJSONArray("events").length());
    }

    @Test
    public void theEndPairsTheStartAndCountsTheWholeDuration() throws Exception {
        JSONObject started = GuardLockLog.lockChange(null, true, "bedtime", "server", "", T0, "lock-1");
        JSONObject open = started.getJSONObject("state");
        long end = T0 + 3 * 60 * 60 * 1000L;

        JSONObject change = GuardLockLog.lockChange(open, false, "", "", "expired", end, "lock-2");
        assertTrue(change.isNull("state"));
        JSONArray events = change.getJSONArray("events");
        assertEquals(1, events.length());
        JSONObject ended = events.getJSONObject(0);
        assertEquals("lock_ended", ended.getString("event"));
        JSONObject extra = ended.getJSONObject("extra");
        assertEquals("lock-1", extra.getString("lock_id"));
        assertEquals("bedtime", extra.getString("reason"));
        assertEquals("expired", extra.getString("how"));
        assertEquals(3 * 60 * 60, extra.getInt("duration_s"));
    }

    @Test
    public void anEndWithoutAnOpenLockReportsNothing() throws Exception {
        JSONObject change = GuardLockLog.lockChange(null, false, "bedtime", "", "expired", T0, "lock-1");
        assertTrue(change.isNull("state"));
        assertEquals(0, change.getJSONArray("events").length());
    }

    @Test
    public void blockedAndUnblockedPairOnTheSameBlockId() throws Exception {
        JSONObject blocked = GuardLockLog.appEvent(true, "block-1", "com.google.android.youtube", "limit", T0);
        JSONObject unblocked = GuardLockLog.appEvent(false, "block-1", "com.google.android.youtube", "", T0 + 60_000);

        assertEquals("app_blocked", blocked.getString("event"));
        assertEquals("limit", blocked.getJSONObject("extra").getString("why"));
        assertEquals("app_unblocked", unblocked.getString("event"));
        assertEquals("block-1", unblocked.getJSONObject("extra").getString("block_id"));
        assertFalse(unblocked.getJSONObject("extra").has("why"));
        assertFalse(blocked.getString("id").equals(unblocked.getString("id")));
    }

    @Test
    public void theQueueDropsItsOldestAndSkipsEventsWithoutAnId() throws Exception {
        JSONArray queue = new JSONArray()
                .put(new JSONObject().put("id", "a"))
                .put(new JSONObject().put("id", "b"));
        JSONArray events = new JSONArray()
                .put(new JSONObject().put("id", "c"))
                .put(new JSONObject().put("event", "app_blocked"))
                .put(new JSONObject().put("id", "d"));

        JSONArray kept = GuardLockLog.enqueue(queue, events, 3);

        assertEquals(3, kept.length());
        assertEquals("b", kept.getJSONObject(0).getString("id"));
        assertEquals("c", kept.getJSONObject(1).getString("id"));
        assertEquals("d", kept.getJSONObject(2).getString("id"));
    }

    @Test
    public void aLockStartCarriesWhatTheMediaStopClosed() throws Exception {
        JSONArray started = GuardLockLog.lockChange(null, true, "bedtime", "clock", "", T0, "lock-1")
                .getJSONArray("events");
        JSONArray withMedia = GuardLockLog.withMediaStopped(
                started, "lock-1", Arrays.asList("com.google.android.youtube", "com.android.chrome"));
        JSONObject extra = withMedia.getJSONObject(0).getJSONObject("extra");

        assertEquals(2, extra.getJSONArray("media_stopped").length());
        assertEquals("com.google.android.youtube", extra.getJSONArray("media_stopped").getString(0));

        // A later stop of one of the same apps does not duplicate it.
        JSONArray again = GuardLockLog.withMediaStopped(
                withMedia, "lock-1", Arrays.asList("com.android.chrome", "com.google.android.maps"));
        JSONArray stopped = again.getJSONObject(0).getJSONObject("extra").getJSONArray("media_stopped");
        assertEquals(3, stopped.length());
        assertEquals("com.google.android.maps", stopped.getString(2));
    }

    @Test
    public void isoUsesTheDevicesClockInUtc() {
        assertEquals("2023-11-14T22:13:20Z", GuardLockLog.iso(T0));
        assertNotNull(GuardLockLog.iso(System.currentTimeMillis()));
    }
}
