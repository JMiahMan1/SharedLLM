package com.jarvisos.app;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertNotNull;
import static org.junit.Assert.assertNull;
import static org.junit.Assert.assertTrue;

import android.content.Context;
import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.RuntimeEnvironment;

/**
 * The device's local timer schedule store: what a sync record does to it,
 * which stale replays are dropped, what stop/snooze change locally and queue
 * for the server, and when the server counts as reachable (the signal that
 * decides whether a due timer rings on the device or through the server's
 * own notice).
 */
@RunWith(RobolectricTestRunner.class)
public class LocalTimerStoreTest {

    private final Context context = RuntimeEnvironment.getApplication();

    private static final long NOW = 1_770_000_000_000L;

    private static String record(String id, String status, String expiresAt, long version) {
        return "{\"timer_id\":\"" + id + "\",\"type\":\"alarm\",\"title\":\"Wake up\","
                + "\"expires_at\":\"" + expiresAt + "\",\"duration_sec\":0,"
                + "\"recurrence\":null,\"sound\":null,\"emoji\":null,"
                + "\"target_device\":null,\"target_devices\":[],\"satellite\":null,"
                + "\"scope\":\"user\",\"status\":\"" + status + "\",\"version\":" + version + "}";
    }

    private static String iso(long epochMs) {
        return java.time.OffsetDateTime.ofInstant(java.time.Instant.ofEpochMilli(epochMs),
                java.time.ZoneOffset.UTC).toString();
    }

    // --- apply / version -----------------------------------------------------

    @Test
    public void appliesARecordAndReadsItBack() {
        assertTrue(LocalTimerStore.apply(context, record("t1", "active", iso(NOW + 60_000), 1)));
        String stored = LocalTimerStore.get(context, "t1");
        assertFalse(stored.isEmpty());
        LocalTimerRules.Record r = LocalTimerRules.parse(stored);
        assertNotNull(r);
        assertEquals("t1", r.timerId);
        assertEquals(1, LocalTimerStore.all(context).size());
    }

    @Test
    public void dropsAMalformedRecord() {
        assertFalse(LocalTimerStore.apply(context, "garbage"));
        assertFalse(LocalTimerStore.apply(context, null));
        assertEquals(0, LocalTimerStore.all(context).size());
    }

    @Test
    public void dropsAnOlderVersionAndKeepsANewerOne() {
        LocalTimerStore.apply(context, record("t1", "active", iso(NOW + 60_000), 5));
        // A replay of the old signal must not resurrect or downgrade it.
        assertFalse(LocalTimerStore.apply(context, record("t1", "cancelled", iso(NOW + 60_000), 4)));
        assertEquals(LocalTimerRules.STATUS_ACTIVE,
                LocalTimerRules.parse(LocalTimerStore.get(context, "t1")).status);
        // The next signal from the server wins.
        assertTrue(LocalTimerStore.apply(context, record("t1", "cancelled", iso(NOW + 60_000), 6)));
        assertEquals(LocalTimerRules.STATUS_CANCELLED,
                LocalTimerRules.parse(LocalTimerStore.get(context, "t1")).status);
    }

    @Test
    public void recordsJsonExposesTheWholeStore() {
        LocalTimerStore.apply(context, record("t1", "active", iso(NOW + 60_000), 1));
        LocalTimerStore.apply(context, record("t2", "active", iso(NOW + 120_000), 2));
        String json = LocalTimerStore.recordsJson(context);
        assertTrue(json.contains("\"t1\""));
        assertTrue(json.contains("\"t2\""));
        assertEquals(2, LocalTimerRules.plan(json, NOW).size());
    }

    // --- local decisions ---------------------------------------------------------

    @Test
    public void markFiredAndMarkMissedRewriteTheStatus() throws Exception {
        LocalTimerStore.apply(context, record("t1", "active", iso(NOW - 60_000), 1));
        LocalTimerStore.markFired(context, "t1");
        assertEquals(LocalTimerRules.STATUS_FIRED, storedStatus("t1"));
        LocalTimerStore.markMissed(context, java.util.List.of("t1"));
        assertEquals(LocalTimerRules.STATUS_MISSED, storedStatus("t1"));
    }

    // fired/missed are local-only decisions: they never cross the wire, so the
    // strict parser refuses them (LocalTimerRulesTest.rejectsUnknownStatus).
    // The store keeps them; this reads the raw status back.
    private String storedStatus(String id) throws Exception {
        return new org.json.JSONObject(LocalTimerStore.get(context, id)).optString("status");
    }

    @Test
    public void localStopCancelsAndQueuesOneCallback() {
        LocalTimerStore.apply(context, record("t1", "active", iso(NOW + 60_000), 1));
        LocalTimerStore.localStop(context, "t1");
        assertEquals(LocalTimerRules.STATUS_CANCELLED,
                LocalTimerRules.parse(LocalTimerStore.get(context, "t1")).status);
        assertEquals(1, LocalTimerStore.pendingCount(context));
        // A second stop (or one after the server cancelled it) queues nothing.
        LocalTimerStore.localStop(context, "t1");
        assertEquals(1, LocalTimerStore.pendingCount(context));
    }

    @Test
    public void snoozeMovesTheMomentAndQueuesTheServerCallback() {
        LocalTimerStore.apply(context, record("t1", "active", iso(NOW), 1));
        long before = System.currentTimeMillis();
        LocalTimerStore.snooze(context, "t1", 5, "timer_snooze");
        LocalTimerRules.Record r = LocalTimerRules.parse(LocalTimerStore.get(context, "t1"));
        assertNotNull(r);
        assertEquals(LocalTimerRules.STATUS_ACTIVE, r.status);
        long due = r.dueMs();
        assertTrue("snoozed due " + due + " not around now+5m",
                due >= before + 5 * 60_000L - 2_000 && due <= System.currentTimeMillis() + 5 * 60_000L + 2_000);
        assertEquals(1, LocalTimerStore.pendingCount(context));
    }

    @Test
    public void snoozeWillNotResurrectACancelledTimer() {
        LocalTimerStore.apply(context, record("t1", "cancelled", iso(NOW), 2));
        LocalTimerStore.snooze(context, "t1", 5, "timer_snooze");
        assertEquals(LocalTimerRules.STATUS_CANCELLED,
                LocalTimerRules.parse(LocalTimerStore.get(context, "t1")).status);
        assertEquals(0, LocalTimerStore.pendingCount(context));
    }

    @Test
    public void ringingIdIsKeptAndCleared() {
        assertEquals("", LocalTimerStore.ringing(context));
        LocalTimerStore.setRinging(context, "t1");
        assertEquals("t1", LocalTimerStore.ringing(context));
        LocalTimerStore.setRinging(context, "");
        assertEquals("", LocalTimerStore.ringing(context));
    }

    // --- server reachability ------------------------------------------------------

    @Test
    public void serverCountsAsReachableOnlyWhileTheStreamSignalIsFresh() {
        assertFalse(LocalTimerStore.serverReachable(context)); // never connected
        TokenBridgePlugin.prefs(context).edit()
                .putLong(LocalTimerStore.KEY_STREAM_HEALTHY_AT, System.currentTimeMillis())
                .apply();
        assertTrue(LocalTimerStore.serverReachable(context));
        TokenBridgePlugin.prefs(context).edit()
                .putLong(LocalTimerStore.KEY_STREAM_HEALTHY_AT,
                        System.currentTimeMillis() - LocalTimerStore.ONLINE_GRACE_MS - 1)
                .apply();
        assertFalse(LocalTimerStore.serverReachable(context));
    }

    // --- pending callbacks -----------------------------------------------------------

    @Test
    public void queuedCallbacksStayQueuedWithoutCredentials() {
        // GuardApi.send returns null with no server/key configured: the
        // callback must stay queued for a later try, never vanish.
        LocalTimerStore.apply(context, record("t1", "active", iso(NOW + 60_000), 1));
        LocalTimerStore.localStop(context, "t1");
        assertEquals(1, LocalTimerStore.pendingCount(context));
        LocalTimerStore.retryPendingSync(context);
        assertEquals(1, LocalTimerStore.pendingCount(context));
    }

    @Test
    public void queueSyncKeepsCallbackAndParams() {
        org.json.JSONObject params = new org.json.JSONObject();
        try {
            params.put("id", "t9");
        } catch (Exception ignored) {
        }
        LocalTimerStore.queueSync(context, "timer_stop", params);
        assertEquals(1, LocalTimerStore.pendingCount(context));
        // retryPendingSync without credentials keeps it (covered above); here
        // just prove the queue survives a round trip through prefs.
        LocalTimerStore.queueSync(context, "timer_snooze", new org.json.JSONObject());
        assertEquals(2, LocalTimerStore.pendingCount(context));
    }

    @Test
    public void unknownTimerReadsAsEmpty() {
        assertEquals("", LocalTimerStore.get(context, "nope"));
        assertEquals("", LocalTimerStore.get(context, null));
        assertNull(LocalTimerRules.parse(LocalTimerStore.get(context, "nope")));
    }
}