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

    // --- replay protection over local terminal/snooze states ----------------------

    private static String pendingJson(Context context) {
        return context.getSharedPreferences("local_timers", Context.MODE_PRIVATE)
                .getString("timer_pending_sync", "[]");
    }

    private static String recurringRecord(String id, String status, String expiresAt, long version) {
        return record(id, status, expiresAt, version).replace("\"recurrence\":null", "\"recurrence\":\"daily\"");
    }

    @Test
    public void equalAndOlderReplaysCannotOverwriteLocalDecisions() throws Exception {
        // fired: an equal-version sync replay must not bring the timer back.
        assertTrue(LocalTimerStore.apply(context, record("fired", "active", iso(NOW + 60_000), 5)));
        LocalTimerStore.markFired(context, "fired");
        assertFalse(LocalTimerStore.apply(context, record("fired", "active", iso(NOW + 60_000), 5)));
        assertFalse(LocalTimerStore.apply(context, record("fired", "active", iso(NOW + 60_000), 4)));
        assertEquals(LocalTimerRules.STATUS_FIRED, storedStatus("fired"));

        // missed: same.
        assertTrue(LocalTimerStore.apply(context, record("missed", "active", iso(NOW + 60_000), 5)));
        LocalTimerStore.markMissed(context, java.util.List.of("missed"));
        assertFalse(LocalTimerStore.apply(context, record("missed", "active", iso(NOW + 60_000), 5)));
        assertEquals(LocalTimerRules.STATUS_MISSED, storedStatus("missed"));

        // snoozed: equal version with the old expiry must not reset the new time.
        assertTrue(LocalTimerStore.apply(context, record("snoozed", "active", iso(NOW), 7)));
        LocalTimerStore.snooze(context, "snoozed", 5, "timer_snooze");
        long snoozedDue = LocalTimerRules.parse(LocalTimerStore.get(context, "snoozed")).dueMs();
        assertFalse(LocalTimerStore.apply(context, record("snoozed", "active", iso(NOW), 7)));
        assertFalse(LocalTimerStore.apply(context, record("snoozed", "cancelled", iso(NOW), 6)));
        assertEquals(snoozedDue, LocalTimerRules.parse(LocalTimerStore.get(context, "snoozed")).dueMs());
        assertEquals(LocalTimerRules.STATUS_ACTIVE, storedStatus("snoozed"));

        // A strictly newer server record still wins.
        assertTrue(LocalTimerStore.apply(context, record("snoozed", "cancelled", iso(NOW), 8)));
        assertEquals(LocalTimerRules.STATUS_CANCELLED, storedStatus("snoozed"));
    }

    @Test
    public void localStopCancelledRejectsEqualReplayToo() throws Exception {
        assertTrue(LocalTimerStore.apply(context, record("t1", "active", iso(NOW + 60_000), 3)));
        LocalTimerStore.localStop(context, "t1");
        assertFalse(LocalTimerStore.apply(context, record("t1", "active", iso(NOW + 60_000), 3)));
        assertFalse(LocalTimerStore.apply(context, record("t1", "active", iso(NOW + 60_000), 2)));
        assertEquals(LocalTimerRules.STATUS_CANCELLED, storedStatus("t1"));
    }

    // --- recurring stop semantics -------------------------------------------------

    @Test
    public void recurringStopSendsEmptyParamsAndLeavesTheNextOccurrenceEligible() throws Exception {
        assertTrue(LocalTimerStore.apply(context,
                recurringRecord("rec", "active", iso(NOW + 60_000), 5)));
        LocalTimerStore.localStop(context, "rec");
        // Not cancelled locally: only this ring is done.
        assertEquals(LocalTimerRules.STATUS_FIRED, storedStatus("rec"));
        org.json.JSONArray pending = new org.json.JSONArray(pendingJson(context));
        assertEquals(1, pending.length());
        org.json.JSONObject item = pending.getJSONObject(0);
        assertEquals("timer_stop", item.getString("callback"));
        org.json.JSONObject params = item.getJSONObject("params");
        assertEquals(0, params.length()); // no id: server Stop for a recurring alarm is empty
        assertFalse(params.has("id"));
        // The next server occurrence (strictly newer version) is active and arms again.
        assertTrue(LocalTimerStore.apply(context,
                recurringRecord("rec", "active", iso(NOW + 120_000), 6)));
        assertEquals(1, LocalTimerRules.plan(LocalTimerStore.recordsJson(context), NOW).size());
        assertEquals("rec", LocalTimerRules.plan(LocalTimerStore.recordsJson(context), NOW).armIds.get(0));
    }

    @Test
    public void nonRecurringStopStillCancelsAndSendsTheId() throws Exception {
        assertTrue(LocalTimerStore.apply(context, record("call", "active", iso(NOW + 60_000), 1)));
        LocalTimerStore.localStop(context, "call");
        assertEquals(LocalTimerRules.STATUS_CANCELLED, storedStatus("call"));
        org.json.JSONArray pending = new org.json.JSONArray(pendingJson(context));
        org.json.JSONObject params = pending.getJSONObject(0).getJSONObject("params");
        assertEquals("call", params.getString("id"));
    }

    // --- snooze creates a new server timer: retire the source when delivered ----------

    @Test
    public void offlineRingSnoozeThenReconnectRetiresTheSourceTimer() throws Exception {
        assertTrue(LocalTimerStore.apply(context, record("old", "active", iso(NOW), 1)));
        LocalTimerStore.setRinging(context, "old");
        LocalTimerStore.snooze(context, "old", 5, "timer_snooze");
        LocalTimerStore.setRinging(context, "");
        assertEquals(LocalTimerRules.STATUS_ACTIVE, storedStatus("old"));
        assertEquals(1, LocalTimerStore.pendingCount(context));

        // The queued item remembers its source outside the server params.
        org.json.JSONObject queued = new org.json.JSONArray(pendingJson(context)).getJSONObject(0);
        assertEquals("old", queued.getString("source_timer_id"));
        assertEquals(1L, queued.getLong("source_version"));
        assertFalse(queued.getJSONObject("params").has("source_timer_id"));

        // Reconnect: the callback is delivered, then the old local record is retired.
        final java.util.concurrent.atomic.AtomicBoolean called = new java.util.concurrent.atomic.AtomicBoolean(false);
        LocalTimerStore.retryPendingSync(context, (c, callback, params) -> {
            called.set(true);
            assertEquals("timer_snooze", callback);
            assertFalse(params.has("source_timer_id"));
            assertFalse(params.has("id"));
            return true;
        });
        assertTrue(called.get());
        assertEquals(0, LocalTimerStore.pendingCount(context));
        assertEquals(LocalTimerRules.STATUS_FIRED, storedStatus("old"));
        assertEquals(0, LocalTimerRules.plan(LocalTimerStore.recordsJson(context),
                System.currentTimeMillis()).size());

        // The server's new timer (new UUID) arrives and is armed normally.
        assertTrue(LocalTimerStore.apply(context,
                record("new-id", "active", iso(System.currentTimeMillis() + 5 * 60_000L), 1)));
        LocalTimerRules.Plan plan = LocalTimerRules.plan(LocalTimerStore.recordsJson(context),
                System.currentTimeMillis());
        assertEquals(1, plan.size());
        assertEquals("new-id", plan.armIds.get(0));

        // An equal replay of the old source still cannot resurrect it.
        assertFalse(LocalTimerStore.apply(context, record("old", "active", iso(NOW), 1)));
    }

    @Test
    public void clearForgetsRecordsCallbacksRingingAndHealthyStamp() {
        assertTrue(LocalTimerStore.apply(context, record("t1", "active", iso(NOW + 60_000), 1)));
        LocalTimerStore.localStop(context, "t1");
        LocalTimerStore.setRinging(context, "t1");
        LocalTimerStore.markServerReachable(context);
        assertTrue(LocalTimerStore.serverReachable(context));
        LocalTimerStore.clear(context);
        assertEquals(0, LocalTimerStore.all(context).size());
        assertEquals(0, LocalTimerStore.pendingCount(context));
        assertEquals("", LocalTimerStore.ringing(context));
        assertFalse(LocalTimerStore.serverReachable(context));
    }

    @Test
    public void applyCancelledStatusStopsMatchingRingingTimer() {
        assertTrue(LocalTimerStore.apply(context, record("t1", "active", iso(NOW + 60_000), 1)));
        LocalTimerStore.setRinging(context, "t1");
        assertEquals("t1", LocalTimerStore.ringing(context));

        // Server cancelled this timer: must clear ringing state.
        assertTrue(LocalTimerStore.apply(context, record("t1", "cancelled", iso(NOW + 60_000), 2)));
        assertEquals("", LocalTimerStore.ringing(context));
        assertEquals(LocalTimerRules.STATUS_CANCELLED,
                LocalTimerRules.parse(LocalTimerStore.get(context, "t1")).status);
    }

    @Test
    public void applyPausedStatusStopsMatchingRingingTimer() {
        assertTrue(LocalTimerStore.apply(context, record("t1", "active", iso(NOW + 60_000), 1)));
        LocalTimerStore.setRinging(context, "t1");

        assertTrue(LocalTimerStore.apply(context, record("t1", "paused", iso(NOW + 60_000), 2)));
        assertEquals("", LocalTimerStore.ringing(context));
        assertEquals(LocalTimerRules.STATUS_PAUSED,
                LocalTimerRules.parse(LocalTimerStore.get(context, "t1")).status);
    }

    @Test
    public void applyNonActiveForDifferentTimerDoesNotStopCurrentRinging() {
        assertTrue(LocalTimerStore.apply(context, record("ringing", "active", iso(NOW + 60_000), 1)));
        assertTrue(LocalTimerStore.apply(context, record("other", "active", iso(NOW + 60_000), 1)));
        LocalTimerStore.setRinging(context, "ringing");

        // Cancelling a different timer must not silence the currently ringing one.
        assertTrue(LocalTimerStore.apply(context, record("other", "cancelled", iso(NOW + 60_000), 2)));
        assertEquals("ringing", LocalTimerStore.ringing(context));
    }

    @Test
    public void applyActiveUpdateKeepsRingingMarker() {
        assertTrue(LocalTimerStore.apply(context, record("t1", "active", iso(NOW + 60_000), 1)));
        LocalTimerStore.setRinging(context, "t1");
        // A newer active sync (e.g. metadata update) should not stop a ringing alarm.
        assertTrue(LocalTimerStore.apply(context, record("t1", "active", iso(NOW + 120_000), 2)));
        assertEquals("t1", LocalTimerStore.ringing(context));
    }

    @Test
    public void silenceForServerUpdateClearsOnlyMatchingStoreRinging() {
        LocalTimerStore.setRinging(context, "t1");
        LocalAlarmRingService.silenceForServerUpdate(context, "t2");
        assertEquals("t1", LocalTimerStore.ringing(context));
        LocalAlarmRingService.silenceForServerUpdate(context, "t1");
        assertEquals("", LocalTimerStore.ringing(context));
    }
}
