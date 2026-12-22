package com.jarvisos.app;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertNotNull;
import static org.junit.Assert.assertNull;
import static org.junit.Assert.assertTrue;

import org.junit.Test;

/**
 * The rules behind the device's local timer schedule: which sync records are
 * kept (and which stale replays are dropped), when a timer is due, what rings
 * when the server cannot announce it, and what a restore after a reboot or a
 * clock change arms versus gives up on.
 */
public class LocalTimerRulesTest {

    private static final long NOW = 1_770_000_000_000L; // a fixed instant, ms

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

    // --- parse -------------------------------------------------------------

    @Test
    public void parsesACompleteRecord() {
        LocalTimerRules.Record r = LocalTimerRules.parse(
                record("t1", "active", iso(NOW + 60_000), 7));
        assertNotNull(r);
        assertEquals("t1", r.timerId);
        assertEquals("alarm", r.type);
        assertEquals("Wake up", r.title);
        assertEquals(7, r.version);
        assertEquals(NOW + 60_000, r.dueMs());
        assertTrue(r.isAlarm());
    }

    @Test
    public void rejectsGarbage() {
        assertNull(LocalTimerRules.parse(null));
        assertNull(LocalTimerRules.parse(""));
        assertNull(LocalTimerRules.parse("  "));
        assertNull(LocalTimerRules.parse("not json"));
        assertNull(LocalTimerRules.parse("{}"));
    }

    @Test
    public void rejectsRecordWithoutId() {
        assertNull(LocalTimerRules.parse(record("", "active", iso(NOW), 1)));
    }

    @Test
    public void rejectsUnknownStatus() {
        // The wire only carries the server's three; local statuses never arrive.
        assertNull(LocalTimerRules.parse(record("t1", "missed", iso(NOW), 1)));
        assertNull(LocalTimerRules.parse(record("t1", "fired", iso(NOW), 1)));
        assertNull(LocalTimerRules.parse(record("t1", "weird", iso(NOW), 1)));
    }

    @Test
    public void storedRecordsParseLocalTerminalStatusesLeniently() {
        LocalTimerRules.Record missed = LocalTimerRules.parseStored(record("t1", "missed", iso(NOW - 1000), 3));
        assertNotNull(missed);
        assertEquals(LocalTimerRules.STATUS_MISSED, missed.status);
        LocalTimerRules.Record fired = LocalTimerRules.parseStored(record("t2", "fired", iso(NOW), 4));
        assertNotNull(fired);
        assertEquals(LocalTimerRules.STATUS_FIRED, fired.status);
        assertNull(LocalTimerRules.parseStored(record("t3", "weird", iso(NOW), 1)));
    }

    @Test
    public void rejectsRecordWithoutUsableVersion() {
        String noVersion = "{\"timer_id\":\"t1\",\"status\":\"active\","
                + "\"expires_at\":\"" + iso(NOW) + "\"}";
        assertNull(LocalTimerRules.parse(noVersion));
        String nullVersion = "{\"timer_id\":\"t1\",\"status\":\"active\",\"version\":null,"
                + "\"expires_at\":\"" + iso(NOW) + "\"}";
        assertNull(LocalTimerRules.parse(nullVersion));
    }

    @Test
    public void rejectsActiveRecordWhoseMomentDoesNotParse() {
        assertNull(LocalTimerRules.parse(record("t1", "active", "yesterday", 1)));
        assertNull(LocalTimerRules.parse(record("t1", "active", "", 1)));
    }

    @Test
    public void cancelledRecordMayCarryNoMoment() {
        LocalTimerRules.Record r = LocalTimerRules.parse(record("t1", "cancelled", "", 3));
        assertNotNull(r);
        assertEquals(LocalTimerRules.STATUS_CANCELLED, r.status);
        assertEquals(0, r.dueMs());
    }

    @Test
    public void defaultsAndListsAreRead() {
        String json = "{\"timer_id\":\"t2\",\"expires_at\":\"" + iso(NOW) + "\","
                + "\"status\":\"active\",\"version\":1,"
                + "\"target_devices\":[\"phone\",\" kitchen \",\"\"],\"scope\":\"household\"}";
        LocalTimerRules.Record r = LocalTimerRules.parse(json);
        assertNotNull(r);
        assertEquals("timer", r.type);
        assertEquals("household", r.scope);
        assertEquals(2, r.targetDevices.size()); // the empty entry is dropped
        assertEquals("phone", r.targetDevices.get(0));
        assertEquals("kitchen", r.targetDevices.get(1)); // trimmed
    }

    // --- version acceptance --------------------------------------------------

    @Test
    public void strictlyNewerVersionWins() {
        assertTrue(LocalTimerRules.accepts(5, 6));
        assertFalse(LocalTimerRules.accepts(5, 5)); // equal is a replay, never overwrites local state
    }

    @Test
    public void olderVersionIsAReplayAndDropped() {
        assertFalse(LocalTimerRules.accepts(6, 5));
        assertFalse(LocalTimerRules.accepts(9, 0));
    }

    @Test
    public void counterRestartAfterEpochFallbackIsAccepted() {
        // The server's version fell back to wall-clock ms (Redis down), then
        // Redis came back and its counter started over at 1: that is newer
        // information, not a replay.
        long epochVersion = System.currentTimeMillis() * 1000; // epoch-ms scale
        assertTrue(epochVersion >= LocalTimerRules.EPOCH_VERSION_FLOOR);
        assertTrue(LocalTimerRules.accepts(epochVersion, 1));
        assertTrue(LocalTimerRules.accepts(epochVersion, 2));
    }

    @Test
    public void backwardsEpochJumpIsADrop() {
        long later = LocalTimerRules.EPOCH_VERSION_FLOOR + 5_000;
        long earlier = LocalTimerRules.EPOCH_VERSION_FLOOR + 1_000;
        assertFalse(LocalTimerRules.accepts(later, earlier));
    }

    // --- due time -------------------------------------------------------------

    @Test
    public void dueMomentParsesUtcAndOffsets() {
        assertEquals(NOW, LocalTimerRules.dueMsFromIso(iso(NOW)));
        // The same instant written with an offset is the same moment.
        String offset = "2026-12-19T12:00:00+02:00";
        long expected = java.time.OffsetDateTime.parse(offset).toInstant().toEpochMilli();
        assertEquals(expected, LocalTimerRules.dueMsFromIso(offset));
        assertEquals(LocalTimerRules.dueMsFromIso("2026-12-19T10:00:00Z"), expected);
    }

    @Test
    public void dueMomentRejectsNonsense() {
        assertEquals(0, LocalTimerRules.dueMsFromIso(null));
        assertEquals(0, LocalTimerRules.dueMsFromIso(""));
        assertEquals(0, LocalTimerRules.dueMsFromIso("noon"));
        assertEquals(0, LocalTimerRules.dueMsFromIso("2026-13-45T99:99"));
    }

    // --- ring decision ----------------------------------------------------------

    @Test
    public void ringsOnlyWhenTheServerCannotAnnounce() {
        LocalTimerRules.Record r = LocalTimerRules.parse(record("t1", "active", iso(NOW), 1));
        assertTrue(LocalTimerRules.ringLocally(r, false)); // offline: the device is the voice
        assertFalse(LocalTimerRules.ringLocally(r, true)); // online: the server rings/notifies
    }

    @Test
    public void anAlarmForThisPhoneRingsWhetherOrNotTheServerIsThere() {
        LocalTimerRules.Record r = LocalTimerRules.parse(
                record("t1", "active", iso(NOW), 1).replaceFirst("\\{", "{\"rings_phone\":true,"));
        assertTrue(LocalTimerRules.ringLocally(r, true));
        assertTrue(LocalTimerRules.ringLocally(r, false));
    }

    @Test
    public void neverRingsWhatIsNotActive() {
        for (String status : new String[]{"paused", "cancelled", "missed", "fired"}) {
            // missed/fired are local-only statuses; build each record directly
            // so the rule is tested for all of them, not just the wire's three.
            LocalTimerRules.Record r = new LocalTimerRules.Record("t1", "alarm", "Wake up",
                    iso(NOW), 0, null, null, null, null, java.util.List.of(), null, "user",
                    status, 1, true, 9);
            assertFalse(status, LocalTimerRules.ringLocally(r, false));
            assertFalse(status, LocalTimerRules.ringLocally(r, true));
        }
        assertFalse(LocalTimerRules.ringLocally(null, false));
    }

    // --- plan --------------------------------------------------------------------

    @Test
    public void planArmsFutureTimersSoonestFirst() {
        // The store maps timer id to record JSON.
        String store = "{" + "\"late\":" + record("late", "active", iso(NOW + 600_000), 1) + ","
                + "\"soon\":" + record("soon", "active", iso(NOW + 60_000), 2) + "}";
        LocalTimerRules.Plan plan = LocalTimerRules.plan(store, NOW);
        assertEquals(2, plan.size());
        assertEquals("soon", plan.armIds.get(0));
        assertEquals(NOW + 60_000, (long) plan.armAtMs.get(0));
        assertEquals("late", plan.armIds.get(1));
        assertEquals(NOW + 600_000, (long) plan.armAtMs.get(1));
        assertTrue(plan.missIds.isEmpty());
    }

    @Test
    public void planRingsAJustMissedMomentImmediately() {
        // A reboot or a doze delay must not swallow a ring that was seconds away.
        String store = "{\"t1\":" + record("t1", "active", iso(NOW - 120_000), 1) + "}";
        LocalTimerRules.Plan plan = LocalTimerRules.plan(store, NOW);
        assertEquals(1, plan.size());
        assertEquals("t1", plan.armIds.get(0));
        assertEquals(NOW, (long) plan.armAtMs.get(0)); // now, not the old moment
        assertTrue(plan.missIds.isEmpty());
    }

    @Test
    public void planGivesUpOnATimerMissedLongAgo() {
        String store = "{\"t1\":" + record("t1", "active",
                iso(NOW - LocalTimerRules.MISSED_GRACE_MS - 1), 1) + "}";
        LocalTimerRules.Plan plan = LocalTimerRules.plan(store, NOW);
        assertEquals(0, plan.size());
        assertEquals(java.util.List.of("t1"), plan.missIds);
    }

    @Test
    public void planSkipsEverythingNotActive() {
        String store = "{"
                + "\"p\":" + record("p", "paused", iso(NOW + 60_000), 1) + ","
                + "\"c\":" + record("c", "cancelled", iso(NOW + 60_000), 2) + ","
                + "\"x\":\"garbage\""
                + "}";
        LocalTimerRules.Plan plan = LocalTimerRules.plan(store, NOW);
        assertEquals(0, plan.size());
        assertTrue(plan.missIds.isEmpty());
    }

    @Test
    public void planSurvivesAnEmptyOrBrokenStore() {
        assertEquals(0, LocalTimerRules.plan(null, NOW).size());
        assertEquals(0, LocalTimerRules.plan("", NOW).size());
        assertEquals(0, LocalTimerRules.plan("not json", NOW).size());
        assertEquals(0, LocalTimerRules.plan("{}", NOW).size());
    }

    // --- snooze -------------------------------------------------------------------

    @Test
    public void snoozeMovesTheMomentAndStaysParsable() {
        String snoozed = LocalTimerRules.snoozedIso(NOW, 5);
        assertEquals(NOW + 5 * 60_000L, LocalTimerRules.dueMsFromIso(snoozed));
        String json = record("t1", "active", snoozed, 4);
        LocalTimerRules.Record r = LocalTimerRules.parse(json);
        assertNotNull(r);
        assertEquals(NOW + 300_000L, r.dueMs());
    }

    @Test
    public void snoozeIsoIsUtcAndRoundTrips() {
        String s = LocalTimerRules.snoozedIso(NOW, 1);
        assertTrue(s, s.endsWith("Z") || s.endsWith("+00:00"));
        // Round-trips through the same parser the server's text uses.
        assertEquals(NOW + 60_000L, LocalTimerRules.dueMsFromIso(s));
    }
}