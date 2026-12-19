package com.jarvisos.app;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertNotNull;
import static org.junit.Assert.assertNull;
import static org.junit.Assert.assertTrue;

import org.json.JSONArray;
import org.json.JSONObject;
import org.junit.Test;

import java.time.Instant;
import java.time.LocalDateTime;
import java.time.ZoneId;
import java.time.ZonedDateTime;

/**
 * The offline schedule evaluator: windows, overnight crossings, school days,
 * time zones, DST, and a corrected (skewed) clock. Pure JVM, no Android.
 */
public class GuardScheduleTest {

    private static final String DENVER = "America/Denver";

    /** An instant as epoch ms, built in the given zone (DST-aware). */
    private static long ms(int year, int month, int day, int hour, int minute, String zone) {
        return ZonedDateTime.of(year, month, day, hour, minute, 0, 0, ZoneId.of(zone)).toInstant().toEpochMilli();
    }

    private static String snapshotJson(String zone, String bedStart, String bedEnd,
                                       String schStart, String schEnd, String[] days) {
        JSONObject o = new JSONObject();
        try {
            o.put("version", GuardSchedule.VERSION);
            o.put("timezone", zone);
            o.put("snapshot_id", "test1234");
            o.put("synced_at", "2026-10-21T12:00:00-06:00");
            o.put("server_time", "2026-10-21T18:00:00+00:00");
            if (bedStart != null) {
                o.put("bedtime", new JSONObject().put("start", bedStart).put("end", bedEnd));
            }
            if (schStart != null) {
                JSONObject s = new JSONObject().put("start", schStart).put("end", schEnd);
                if (days != null) s.put("days", new JSONArray(days));
                o.put("school", s);
            }
        } catch (Exception e) {
            throw new AssertionError(e);
        }
        return o.toString();
    }

    private static GuardSchedule.Snapshot parse(String json) {
        return GuardSchedule.parse(json);
    }

    // --- parsing -------------------------------------------------------------

    @Test
    public void garbageAndUnknownVersionsAreRejected() {
        assertNull(GuardSchedule.parse(null));
        assertNull(GuardSchedule.parse(""));
        assertNull(GuardSchedule.parse("not json"));
        assertNull(GuardSchedule.parse("{\"version\":\"jarvis-guard-schedule-v2\"}"));
        // No windows at all: nothing to enforce offline, so no snapshot.
        assertNull(parse(snapshotJson(DENVER, null, null, null, null, null)));
    }

    @Test
    public void windowsAndDaysAreRead() {
        GuardSchedule.Snapshot s = parse(snapshotJson(DENVER, "21:00", "06:30", "08:00", "15:30",
                new String[] {"mon", "tue", "wed", "thu", "fri"}));
        assertNotNull(s);
        assertEquals(DENVER, s.zoneName);
        assertEquals(21 * 60, s.bedtime.startMin);
        assertEquals(6 * 60 + 30, s.bedtime.endMin);
        assertEquals(5, s.schoolDays.size());
        assertEquals("test1234", s.snapshotId);
    }

    @Test
    public void malformedTimesMakeNoWindow() {
        // start == end is not a window (the server never sends it; a hand-built one is ignored)
        assertNull(parse(snapshotJson(DENVER, "21:00", "21:00", null, null, null)));
        // half a window is no window
        assertNull(parse(snapshotJson(DENVER, "21:00", "nonsense", null, null, null)));
        assertNull(GuardSchedule.hhmmToMin("24:00"));
        assertNull(GuardSchedule.hhmmToMin("12:60"));
        assertNull(GuardSchedule.hhmmToMin("12"));
        assertEquals(Integer.valueOf(12 * 60 + 30), GuardSchedule.hhmmToMin("12:30"));
    }

    // --- bedtime windows -----------------------------------------------------

    @Test
    public void lockedInsideTheBedtimeWindow() {
        GuardSchedule.Snapshot s = parse(snapshotJson(DENVER, "21:00", "06:30", null, null, null));
        // Wednesday 21:10 Denver
        GuardSchedule.State st = GuardSchedule.evaluate(s, ms(2026, 10, 21, 21, 10, DENVER));
        assertTrue(st.locked);
        assertEquals("bedtime", st.reason);
        // The window ends Thursday 06:30.
        assertEquals(ms(2026, 10, 22, 6, 30, DENVER), st.windowEndMs);
        assertEquals(st.windowEndMs, st.nextChangeMs);
    }

    @Test
    public void notLockedOutsideTheBedtimeWindow() {
        GuardSchedule.Snapshot s = parse(snapshotJson(DENVER, "21:00", "06:30", null, null, null));
        GuardSchedule.State st = GuardSchedule.evaluate(s, ms(2026, 10, 21, 12, 0, DENVER));
        assertTrue(!st.locked);
        assertEquals("", st.reason);
        assertEquals(0L, st.windowEndMs);
        // The next change is tonight's bedtime.
        assertEquals(ms(2026, 10, 21, 21, 0, DENVER), st.nextChangeMs);
        assertEquals("bedtime", st.nextReason);
    }

    @Test
    public void overnightWindowBeforeItsEndIsStillLocked() {
        GuardSchedule.Snapshot s = parse(snapshotJson(DENVER, "21:00", "06:30", null, null, null));
        // Wednesday 05:00: inside the window that started Tuesday 21:00.
        GuardSchedule.State st = GuardSchedule.evaluate(s, ms(2026, 10, 21, 5, 0, DENVER));
        assertTrue(st.locked);
        assertEquals("bedtime", st.reason);
        assertEquals(ms(2026, 10, 21, 6, 30, DENVER), st.windowEndMs);
    }

    @Test
    public void windowBoundsAreStartInclusiveEndExclusive() {
        GuardSchedule.Snapshot s = parse(snapshotJson(DENVER, "21:00", "06:30", null, null, null));
        assertTrue(GuardSchedule.evaluate(s, ms(2026, 10, 21, 21, 0, DENVER)).locked);
        assertTrue(!GuardSchedule.evaluate(s, ms(2026, 10, 22, 6, 30, DENVER)).locked);
    }

    // --- school windows ------------------------------------------------------

    @Test
    public void schoolLocksOnWeekdaysNotWeekends() {
        GuardSchedule.Snapshot s = parse(snapshotJson(DENVER, null, null, "08:00", "15:30",
                new String[] {"mon", "tue", "wed", "thu", "fri"}));
        // Wednesday 10:00
        GuardSchedule.State wed = GuardSchedule.evaluate(s, ms(2026, 10, 21, 10, 0, DENVER));
        assertTrue(wed.locked);
        assertEquals("school", wed.reason);
        assertEquals(ms(2026, 10, 21, 15, 30, DENVER), wed.windowEndMs);
        // Saturday 10:00 - school does not apply; the next start is Monday 08:00.
        GuardSchedule.State sat = GuardSchedule.evaluate(s, ms(2026, 10, 24, 10, 0, DENVER));
        assertTrue(!sat.locked);
        assertEquals(ms(2026, 10, 26, 8, 0, DENVER), sat.nextChangeMs);
        assertEquals("school", sat.nextReason);
    }

    @Test
    public void schoolDaysCanBeWeekendOnly() {
        GuardSchedule.Snapshot s = parse(snapshotJson(DENVER, null, null, "09:00", "17:00",
                new String[] {"sat", "sun"}));
        assertTrue(GuardSchedule.evaluate(s, ms(2026, 10, 25, 10, 0, DENVER)).locked); // Sunday
        assertTrue(!GuardSchedule.evaluate(s, ms(2026, 10, 21, 10, 0, DENVER)).locked); // Wednesday
    }

    @Test
    public void missingSchoolDaysDefaultToWeekdays() {
        GuardSchedule.Snapshot s = parse(snapshotJson(DENVER, null, null, "08:00", "15:30", null));
        assertTrue(GuardSchedule.evaluate(s, ms(2026, 10, 21, 10, 0, DENVER)).locked); // Wednesday
        assertTrue(!GuardSchedule.evaluate(s, ms(2026, 10, 24, 10, 0, DENVER)).locked); // Saturday
    }

    @Test
    public void bedtimeIsCheckedBeforeSchool() {
        // Overlapping windows: 09:00-11:00 daily and school 08:00-15:30 weekdays.
        GuardSchedule.Snapshot s = parse(snapshotJson(DENVER, "09:00", "11:00", "08:00", "15:30",
                new String[] {"mon", "tue", "wed", "thu", "fri"}));
        GuardSchedule.State st = GuardSchedule.evaluate(s, ms(2026, 10, 21, 10, 0, DENVER));
        assertTrue(st.locked);
        assertEquals("bedtime", st.reason); // the server's order: bedtime first
    }

    @Test
    public void lockedNextChangeIsTheWindowEndWithAReason() {
        GuardSchedule.Snapshot s = parse(snapshotJson(DENVER, "09:00", "11:00", "08:00", "15:30",
                new String[] {"mon", "tue", "wed", "thu", "fri"}));
        // Wednesday 10:00: bedtime is active and wins the reason; the next
        // change is its 11:00 end, not a no-op start inside the locked window.
        GuardSchedule.State st = GuardSchedule.evaluate(s, ms(2026, 10, 21, 10, 0, DENVER));
        assertTrue(st.locked);
        assertEquals("bedtime", st.reason);
        assertEquals(ms(2026, 10, 21, 11, 0, DENVER), st.windowEndMs);
        assertEquals(st.windowEndMs, st.nextChangeMs);
        assertEquals("bedtime", st.nextReason);
        // At 11:05 bedtime ended and the overlapping school window holds.
        GuardSchedule.State school = GuardSchedule.evaluate(s, ms(2026, 10, 21, 11, 5, DENVER));
        assertTrue(school.locked);
        assertEquals("school", school.reason);
        assertEquals(ms(2026, 10, 21, 15, 30, DENVER), school.windowEndMs);
        assertEquals(school.windowEndMs, school.nextChangeMs);
        assertEquals("school", school.nextReason);
        // At 11:00 exactly the bedtime half-open end leaves school in force.
        GuardSchedule.State edge = GuardSchedule.evaluate(s, ms(2026, 10, 21, 11, 0, DENVER));
        assertTrue(edge.locked);
        assertEquals("school", edge.reason);
    }

    @Test
    public void overnightSchoolWindowUsesTheStartDaysWeekday() {
        // School 21:00-06:30 Monday-Friday: Friday night into Saturday morning
        // belongs to Friday (locked), Sunday night into Monday morning belongs
        // to Sunday (not a school day, unlocked).
        GuardSchedule.Snapshot s = parse(snapshotJson(DENVER, null, null, "21:00", "06:30",
                new String[] {"mon", "tue", "wed", "thu", "fri"}));
        GuardSchedule.State friNight = GuardSchedule.evaluate(s, ms(2026, 10, 23, 22, 0, DENVER));
        assertTrue(friNight.locked);
        assertEquals("school", friNight.reason);
        assertEquals(ms(2026, 10, 24, 6, 30, DENVER), friNight.windowEndMs);
        GuardSchedule.State satMorning = GuardSchedule.evaluate(s, ms(2026, 10, 24, 5, 0, DENVER));
        assertTrue(satMorning.locked);
        assertEquals("school", satMorning.reason);
        assertEquals(ms(2026, 10, 24, 6, 30, DENVER), satMorning.windowEndMs);
        GuardSchedule.State satNight = GuardSchedule.evaluate(s, ms(2026, 10, 24, 22, 0, DENVER));
        assertTrue(!satNight.locked);
        GuardSchedule.State sunMorning = GuardSchedule.evaluate(s, ms(2026, 10, 25, 5, 0, DENVER));
        assertTrue(!sunMorning.locked);
        GuardSchedule.State monMorning = GuardSchedule.evaluate(s, ms(2026, 10, 26, 5, 0, DENVER));
        assertTrue(!monMorning.locked);
        GuardSchedule.State monNight = GuardSchedule.evaluate(s, ms(2026, 10, 26, 22, 0, DENVER));
        assertTrue(monNight.locked);
        assertEquals("school", monNight.reason);
        // From Saturday midday the next school start is Monday 21:00.
        GuardSchedule.State satNoon = GuardSchedule.evaluate(s, ms(2026, 10, 24, 12, 0, DENVER));
        assertTrue(!satNoon.locked);
        assertEquals(ms(2026, 10, 26, 21, 0, DENVER), satNoon.nextChangeMs);
        assertEquals("school", satNoon.nextReason);
    }

    @Test
    public void nextChangeIsTheEarliestOfEndsAndStarts() {
        GuardSchedule.Snapshot s = parse(snapshotJson(DENVER, "21:00", "06:30", "08:00", "15:30",
                new String[] {"mon", "tue", "wed", "thu", "fri"}));
        // Wednesday 07:00, unlocked: school starts at 08:00, before tonight's bedtime.
        GuardSchedule.State morning = GuardSchedule.evaluate(s, ms(2026, 10, 21, 7, 0, DENVER));
        assertTrue(!morning.locked);
        assertEquals(ms(2026, 10, 21, 8, 0, DENVER), morning.nextChangeMs);
        assertEquals("school", morning.nextReason);
        // Wednesday 16:00, unlocked: school is over, bedtime comes at 21:00.
        GuardSchedule.State afternoon = GuardSchedule.evaluate(s, ms(2026, 10, 21, 16, 0, DENVER));
        assertEquals(ms(2026, 10, 21, 21, 0, DENVER), afternoon.nextChangeMs);
        assertEquals("bedtime", afternoon.nextReason);
    }

    // --- time zones ----------------------------------------------------------

    @Test
    public void windowsAreEvaluatedInTheHouseholdZoneNotTheDeviceZone() {
        GuardSchedule.Snapshot s = parse(snapshotJson(DENVER, "21:00", "06:30", null, null, null));
        // Wednesday 21:10 Denver is Thursday 03:10 UTC - the device zone must not move the window.
        long instant = ms(2026, 10, 21, 21, 10, DENVER);
        assertTrue(GuardSchedule.evaluate(s, instant, 0L, ZoneId.of("UTC")).locked);
        assertTrue(GuardSchedule.evaluate(s, instant, 0L, ZoneId.of("Asia/Tokyo")).locked);
        // The same instant in Tokyo local terms (Thursday 04:10 JST) is outside Denver's window
        // only if evaluated in Tokyo - which is exactly what must NOT happen.
        long tokyoMorning = ms(2026, 10, 22, 10, 0, "Asia/Tokyo"); // Thursday 10:00 JST = Wednesday 19:00 Denver
        assertTrue(!GuardSchedule.evaluate(s, tokyoMorning, 0L, ZoneId.of("Asia/Tokyo")).locked);
    }

    @Test
    public void unusableSnapshotZoneFallsBackToTheDeviceZone() {
        GuardSchedule.Snapshot s = parse(snapshotJson("Mars/Olympus", "21:00", "06:30", null, null, null));
        assertNotNull(s);
        assertNull(s.zone);
        ZoneId utc = ZoneId.of("UTC");
        // 21:10 UTC is inside the window when the device zone is the deciding one.
        assertTrue(GuardSchedule.evaluate(s, ms(2026, 10, 21, 21, 10, "UTC"), 0L, utc).locked);
    }

    @Test
    public void deviceTimeZoneChangesDoNotMoveTheHouseholdSchedule() {
        GuardSchedule.Snapshot s = parse(snapshotJson(DENVER, "21:00", "06:30", null, null, null));
        long instant = ms(2026, 10, 21, 21, 10, DENVER);
        GuardSchedule.State a = GuardSchedule.evaluate(s, instant, 0L, ZoneId.of("UTC"));
        GuardSchedule.State b = GuardSchedule.evaluate(s, instant, 0L, ZoneId.of("Europe/Berlin"));
        assertEquals(a.locked, b.locked);
        assertEquals(a.reason, b.reason);
        assertEquals(a.windowEndMs, b.windowEndMs);
    }

    // --- DST -----------------------------------------------------------------

    @Test
    public void dstSpringForwardWindowEndResolves() {
        // 2026-03-08 is Denver's spring-forward day (02:00 -> 03:00). A window
        // that starts before the gap and ends after it still resolves to a
        // real instant (the end lands on the post-transition offset).
        GuardSchedule.Snapshot s = parse(snapshotJson(DENVER, "01:00", "04:00", null, null, null));
        GuardSchedule.State st = GuardSchedule.evaluate(s, ms(2026, 3, 8, 1, 30, DENVER));
        assertTrue(st.locked);
        assertEquals("bedtime", st.reason);
        assertEquals(ms(2026, 3, 8, 4, 0, DENVER), st.windowEndMs);
        // After the (short) night: unlocked, next bedtime tomorrow.
        GuardSchedule.State after = GuardSchedule.evaluate(s, ms(2026, 3, 8, 12, 0, DENVER));
        assertTrue(!after.locked);
        assertEquals(ms(2026, 3, 9, 1, 0, DENVER), after.nextChangeMs);
    }

    @Test
    public void dstFallBackNightStillLocksAndUnlocks() {
        // 2026-11-01 is Denver's fall-back day (02:00 -> 01:00). The evening
        // window and its end are unaffected.
        GuardSchedule.Snapshot s = parse(snapshotJson(DENVER, "21:00", "06:30", null, null, null));
        GuardSchedule.State st = GuardSchedule.evaluate(s, ms(2026, 11, 1, 21, 30, DENVER));
        assertTrue(st.locked);
        assertEquals(ms(2026, 11, 2, 6, 30, DENVER), st.windowEndMs);
        GuardSchedule.State after = GuardSchedule.evaluate(s, ms(2026, 11, 2, 7, 0, DENVER));
        assertTrue(!after.locked);
    }

    @Test
    public void dstFallBackRepeatedHourKeepsWindowCoveredThroughSecondPass() {
        // 2026-11-01 Denver: 01:00-01:59 happens twice (MDT -06, then MST -07).
        // A window ending at 01:30 must end at the second 01:30, not the first.
        GuardSchedule.Snapshot s = parse(snapshotJson(DENVER, "01:00", "01:30", null, null, null));
        long first0110 = Instant.parse("2026-11-01T07:10:00Z").toEpochMilli(); // 01:10 MDT
        long second0110 = Instant.parse("2026-11-01T08:10:00Z").toEpochMilli(); // 01:10 MST
        long second0130 = Instant.parse("2026-11-01T08:30:00Z").toEpochMilli(); // 01:30 MST
        GuardSchedule.State first = GuardSchedule.evaluate(s, first0110);
        assertTrue(first.locked);
        assertEquals("bedtime", first.reason);
        assertEquals(second0130, first.windowEndMs);
        GuardSchedule.State second = GuardSchedule.evaluate(s, second0110);
        assertTrue(second.locked);
        assertEquals(second0130, second.windowEndMs);
        GuardSchedule.State after = GuardSchedule.evaluate(s, second0130);
        assertTrue(!after.locked);
    }

    @Test
    public void dstFallBackNextStartDoesNotSkipTheSecondOccurrence() {
        // Window 01:45-02:30. At 01:10 MST (the second pass) the next start is
        // the second 01:45 MST, not tomorrow's 01:45.
        GuardSchedule.Snapshot s = parse(snapshotJson(DENVER, "01:45", "02:30", null, null, null));
        long first0010 = Instant.parse("2026-11-01T07:10:00Z").toEpochMilli(); // 01:10 MDT
        long second0010 = Instant.parse("2026-11-01T08:10:00Z").toEpochMilli(); // 01:10 MST
        long first0145 = Instant.parse("2026-11-01T07:45:00Z").toEpochMilli(); // 01:45 MDT
        long second0145 = Instant.parse("2026-11-01T08:45:00Z").toEpochMilli(); // 01:45 MST
        GuardSchedule.State before = GuardSchedule.evaluate(s, first0010);
        assertTrue(!before.locked);
        assertEquals(first0145, before.nextChangeMs);
        assertEquals("bedtime", before.nextReason);
        GuardSchedule.State between = GuardSchedule.evaluate(s, second0010);
        assertTrue(!between.locked);
        assertEquals(second0145, between.nextChangeMs);
        assertEquals("bedtime", between.nextReason);
    }

    // --- clock skew correction -----------------------------------------------

    @Test
    public void boundedClockOffsetCorrectsASkewedDeviceClock() {
        GuardSchedule.Snapshot s = parse(snapshotJson(DENVER, "21:00", "06:30", null, null, null));
        long trueInstant = ms(2026, 10, 21, 21, 10, DENVER);
        long skewed = trueInstant - 3_600_000L; // the device clock runs one hour behind
        // Uncorrected, the skewed clock reads 20:10 - outside the window.
        assertTrue(!GuardSchedule.evaluate(s, skewed).locked);
        // With the trusted offset, the same instant locks.
        assertTrue(GuardSchedule.evaluate(s, skewed, 3_600_000L, ZoneId.of(DENVER)).locked);
    }

    @Test
    public void noSnapshotMeansNoOfflineLock() {
        GuardSchedule.State st = GuardSchedule.evaluate(null, ms(2026, 10, 21, 21, 10, DENVER));
        assertTrue(!st.locked);
        assertEquals(0L, st.nextChangeMs);
    }

    @Test
    public void endOfWindowHelperMatchesServerSemantics() {
        GuardSchedule.Window overnight = new GuardSchedule.Window(21 * 60, 6 * 60 + 30);
        ZonedDateTime wedNight = ZonedDateTime.of(LocalDateTime.of(2026, 10, 21, 22, 0), ZoneId.of(DENVER));
        assertEquals(ZonedDateTime.of(LocalDateTime.of(2026, 10, 22, 6, 30), ZoneId.of(DENVER)),
                overnight.endOf(wedNight));
        ZonedDateTime wedDawn = ZonedDateTime.of(LocalDateTime.of(2026, 10, 21, 5, 0), ZoneId.of(DENVER));
        assertEquals(ZonedDateTime.of(LocalDateTime.of(2026, 10, 21, 6, 30), ZoneId.of(DENVER)),
                overnight.endOf(wedDawn));
        assertNull(overnight.endOf(ZonedDateTime.of(LocalDateTime.of(2026, 10, 21, 12, 0), ZoneId.of(DENVER))));
    }
}