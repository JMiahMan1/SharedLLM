package com.jarvisos.app;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;

import android.content.Context;
import android.content.SharedPreferences;

import org.json.JSONObject;
import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.RuntimeEnvironment;

/**
 * How the cached offline schedule merges with the server's status
 * (docs/MDM.md "Offline schedule enforcement"): while the status is fresh the
 * server is the authority, exactly as before the snapshot existed; once it is
 * stale the phone's own clock and the cached windows decide, the server's own
 * last word still holds while it runs, and a usage-shaped lock keeps holding
 * until the server can answer again.
 */
@RunWith(RobolectricTestRunner.class)
public class GuardScheduleMergeTest {

    private final Context context = RuntimeEnvironment.getApplication();

    private static final long STALE = 10 * 60_000L; // older than STATUS_FRESH_MS

    // --- helpers -----------------------------------------------------------------

    private SharedPreferences prefs() {
        return GuardApi.prefs(context);
    }

    private void putStatus(JSONObject status, long statusAtMs) {
        prefs().edit()
                .putString(GuardApi.KEY_STATUS, status.toString())
                .putLong(GuardApi.KEY_STATUS_AT, statusAtMs)
                .apply();
    }

    private void putSnapshot(String bedtimeStart, String bedtimeEnd, long storedAtMs) {
        String json = "{\"version\":\"jarvis-guard-schedule-v1\",\"timezone\":\"UTC\","
                + "\"bedtime\":{\"start\":\"" + bedtimeStart + "\",\"end\":\"" + bedtimeEnd + "\"}}";
        prefs().edit()
                .putString(GuardApi.KEY_SCHEDULE, json)
                .putLong(GuardApi.KEY_SCHEDULE_AT, storedAtMs)
                .apply();
    }

    private static JSONObject status(boolean locked, String reason, String untilIso,
            String nextLockAtIso, String nextLockReason) {
        try {
            return new JSONObject()
                    .put("protected", true)
                    .put("locked", locked)
                    .put("reason", reason)
                    .put("until", untilIso)
                    .put("next_lock_at", nextLockAtIso)
                    .put("next_lock_reason", nextLockReason);
        } catch (Exception e) {
            throw new AssertionError(e);
        }
    }

    private static String iso(long epochMs) {
        return java.time.OffsetDateTime.ofInstant(java.time.Instant.ofEpochMilli(epochMs),
                java.time.ZoneOffset.UTC).toString();
    }

    /** A two-hour bedtime window around (or away from) now, in the snapshot's UTC. */
    private static String[] windowAround(long centerMs) {
        java.time.ZonedDateTime z = java.time.Instant.ofEpochMilli(centerMs)
                .atZone(java.time.ZoneOffset.UTC);
        String start = String.format(java.util.Locale.ROOT, "%02d:%02d",
                z.minusHours(1).getHour(), z.minusHours(1).getMinute());
        String end = String.format(java.util.Locale.ROOT, "%02d:%02d",
                z.plusHours(1).getHour(), z.plusHours(1).getMinute());
        return new String[] {start, end};
    }

    // --- fresh status: the server stays the authority -----------------------------

    @Test
    public void freshStatusTheServerLocksSoThePhoneLocks() {
        long now = System.currentTimeMillis();
        putStatus(status(true, "limit", iso(now + 3_600_000L), "", ""), now);
        assertTrue(GuardApi.isLocked(context));
        assertEquals("limit", GuardApi.lockReason(context));
    }

    @Test
    public void freshStatusTheServerUnlocksAndNothingIsComingSoThePhoneIsFree() {
        long now = System.currentTimeMillis();
        putStatus(status(false, "", "", "", ""), now);
        assertFalse(GuardApi.isLocked(context));
        assertEquals("", GuardApi.lockReason(context));
    }

    @Test
    public void freshStatusServerUnlockedButTheClockLockIsDueStillLocks() {
        long now = System.currentTimeMillis();
        putStatus(status(false, "", "", iso(now - 60_000L), "chores"), now);
        assertTrue(GuardApi.isLocked(context));
        assertEquals("chores", GuardApi.lockReason(context));
    }

    // --- stale status: the cached schedule decides --------------------------------

    @Test
    public void staleStatusBedtimeOnTheClockLocksThePhone() {
        long now = System.currentTimeMillis();
        putStatus(status(false, "", "", "", ""), now - STALE);
        String[] w = windowAround(now);
        putSnapshot(w[0], w[1], now - STALE);
        assertTrue(GuardApi.isLocked(context));
        assertEquals("bedtime", GuardApi.lockReason(context));
    }

    @Test
    public void staleStatusTheWindowHasEndedSoThePhoneIsFreeAgain() {
        // The fix over the old behaviour: a cached "bedtime" next-lock time that
        // has passed must not lock the phone forever - the schedule knows the
        // window ended, and the server's last word (unlocked) agrees.
        long now = System.currentTimeMillis();
        putStatus(status(false, "", "", iso(now - 3_600_000L), "bedtime"), now - STALE);
        java.time.ZonedDateTime z = java.time.Instant.ofEpochMilli(now - 3_600_000L)
                .atZone(java.time.ZoneOffset.UTC);
        String start = String.format(java.util.Locale.ROOT, "%02d:%02d",
                z.minusHours(2).getHour(), z.minusHours(2).getMinute());
        putSnapshot(start, String.format(java.util.Locale.ROOT, "%02d:%02d",
                z.getHour(), z.getMinute()), now - STALE);
        assertFalse(GuardApi.isLocked(context));
        assertEquals("", GuardApi.lockReason(context));
    }

    @Test
    public void staleStatusAUsageLockTheServerAnnouncedKeepsHolding() {
        // Offline the phone cannot count minutes: a chores-shaped lock stays
        // until the server can answer again (docs/MDM.md).
        long now = System.currentTimeMillis();
        putStatus(status(false, "", "", iso(now - 60_000L), "chores"), now - STALE);
        String[] w = windowAround(now - 7_200_000L); // a window long ended
        putSnapshot(w[0], w[1], now - STALE);
        assertTrue(GuardApi.isLocked(context));
        assertEquals("chores", GuardApi.lockReason(context));
    }

    @Test
    public void staleStatusTheServerLockWithItsTimeStillToRunHolds() {
        long now = System.currentTimeMillis();
        putStatus(status(true, "limit", iso(now + 3_600_000L), "", ""), now - STALE);
        String[] w = windowAround(now - 7_200_000L);
        putSnapshot(w[0], w[1], now - STALE);
        assertTrue(GuardApi.isLocked(context));
        assertEquals("limit", GuardApi.lockReason(context));
    }

    @Test
    public void staleStatusTheServerLockUntilPassedEnds() {
        long now = System.currentTimeMillis();
        putStatus(status(true, "limit", iso(now - 3_600_000L), "", ""), now - STALE);
        String[] w = windowAround(now - 7_200_000L);
        putSnapshot(w[0], w[1], now - STALE);
        assertFalse(GuardApi.isLocked(context));
    }

    @Test
    public void staleStatusAnIndefiniteServerLockNeverLiftsOnItsOwn() {
        long now = System.currentTimeMillis();
        putStatus(status(true, "limit", "", "", ""), now - STALE);
        String[] w = windowAround(now - 7_200_000L);
        putSnapshot(w[0], w[1], now - STALE);
        assertTrue(GuardApi.isLocked(context));
        assertEquals("limit", GuardApi.lockReason(context));
    }

    @Test
    public void staleStatusWithoutASnapshotFallsBackToTheOldBehaviour() {
        long now = System.currentTimeMillis();
        putStatus(status(false, "", "", iso(now - 60_000L), "chores"), now - STALE);
        // No snapshot stored at all: exactly the pre-snapshot logic.
        assertTrue(GuardApi.isLocked(context));
        assertEquals("chores", GuardApi.lockReason(context));
    }

    @Test
    public void staleStatusWithoutASnapshotTheServerLockUntilStillHolds() {
        // With no cached schedule a stale status must not drop the server's
        // own lock while its until still runs - the pre-snapshot behaviour,
        // which is the safe direction (docs/MDM.md).
        long now = System.currentTimeMillis();
        putStatus(status(true, "limit", iso(now + 3_600_000L), "", ""), now - STALE);
        assertTrue(GuardApi.isLocked(context));
        assertEquals("limit", GuardApi.lockReason(context));
    }

    // --- granted_until, paused precedence, overlay, clock correction ---------------

    @Test
    public void staleStatusGrantedTimeLiftsTheCachedSchedule() {
        long now = System.currentTimeMillis();
        putStatus(status(true, "bedtime", iso(now + 3_600_000L), "", ""), now - STALE);
        String[] w = windowAround(now);
        putSnapshot(w[0], w[1], now - STALE);
        prefs().edit().putLong(GuardApi.KEY_GRANTED_UNTIL, now + 1_800_000L).apply();
        assertFalse(GuardApi.isLocked(context));
        assertEquals("", GuardApi.lockReason(context));
        // Once the granted time has passed the schedule locks again.
        prefs().edit().putLong(GuardApi.KEY_GRANTED_UNTIL, now - 1_000L).apply();
        assertTrue(GuardApi.isLocked(context));
        assertEquals("bedtime", GuardApi.lockReason(context));
    }

    @Test
    public void staleServerPauseKeepsPrecedenceOverScheduleAndGrant() {
        long now = System.currentTimeMillis();
        putStatus(status(true, "paused", "", "", ""), now - STALE);
        String[] w = windowAround(now);
        putSnapshot(w[0], w[1], now - STALE);
        prefs().edit().putLong(GuardApi.KEY_GRANTED_UNTIL, now + 1_800_000L).apply();
        assertTrue(GuardApi.isLocked(context));
        assertEquals("paused", GuardApi.lockReason(context));
    }

    @Test
    public void offlineOverlayLockAndUnlockAreMirroredByLockReason() {
        long now = System.currentTimeMillis();
        putStatus(status(false, "", "", "", ""), now - STALE);
        // A parent's offline lock newer than the status locks like a pause.
        long lockAtS = now / 1000L;
        context.getSharedPreferences(OfflineMode.PREFS, Context.MODE_PRIVATE).edit()
                .putString("overlay", "{\"lock_until\":0,\"lock_at\":" + lockAtS + ",\"unlocked_until\":0}")
                .apply();
        assertTrue(GuardApi.isLocked(context));
        assertEquals("paused", GuardApi.lockReason(context));

        // A newer offline unlock lifts a stale server pause.
        putStatus(status(true, "paused", "", "", ""), now - STALE);
        context.getSharedPreferences(OfflineMode.PREFS, Context.MODE_PRIVATE).edit()
                .putString("overlay", "{\"lock_until\":-1,\"lock_at\":" + lockAtS + ",\"unlocked_until\":0}")
                .apply();
        assertFalse(GuardApi.isLocked(context));
        assertEquals("", GuardApi.lockReason(context));
    }

    @Test
    public void correctedClockIsUsedForServerUntilAndInvalidatedOnClockChange() {
        long now = System.currentTimeMillis();
        putStatus(status(true, "limit", iso(now - 1_800_000L), "", ""), now);
        // Raw clock is past until; a -2h correction puts server time before it.
        prefs().edit()
                .putLong(GuardApi.KEY_CLOCK_OFFSET_MS, -2 * 3_600_000L)
                .putLong(GuardApi.KEY_CLOCK_OFFSET_AT, now)
                .apply();
        assertTrue(GuardApi.isLocked(context));
        assertEquals("limit", GuardApi.lockReason(context));
        GuardApi.invalidateClockOffset(context);
        assertEquals(0L, GuardApi.clockOffsetMs(context));
        assertFalse(GuardApi.isLocked(context));
    }

    @Test
    public void statusStampedInTheFutureIsNotFresh() {
        long now = System.currentTimeMillis();
        putStatus(status(true, "limit", iso(now + 3_600_000L), "", ""), now + 60_000L);
        assertFalse(GuardApi.statusFresh(context));
    }

    @Test
    public void bleScheduleMustBeValidBeforeStoringOrChangingTheClock() {
        long now = System.currentTimeMillis();
        String valid = "{\"version\":\"jarvis-guard-schedule-v1\",\"timezone\":\"UTC\","
                + "\"bedtime\":{\"start\":\"21:00\",\"end\":\"06:30\"}}";
        try {
            GuardApi.applyBleSchedule(context, "{}", 3_600_000L);
            org.junit.Assert.fail("invalid snapshot accepted");
        } catch (Exception expected) {
            // malformed/unknown-version snapshot is refused
        }
        assertEquals("", prefs().getString(GuardApi.KEY_SCHEDULE, ""));
        assertEquals(0L, GuardApi.clockOffsetMs(context));
        try {
            GuardApi.applyBleSchedule(context, valid, 3_600_000L);
        } catch (Exception e) {
            throw new AssertionError(e);
        }
        org.junit.Assert.assertNotNull(GuardApi.scheduleSnapshot(context));
        assertEquals(3_600_000L, GuardApi.clockOffsetMs(context));
        GuardApi.invalidateClockOffset(context);
        assertEquals(0L, GuardApi.clockOffsetMs(context));
    }
}