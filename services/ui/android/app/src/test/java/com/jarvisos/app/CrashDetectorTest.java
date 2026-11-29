package com.jarvisos.app;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertNotNull;
import static org.junit.Assert.assertNull;
import static org.junit.Assert.assertTrue;

import org.json.JSONObject;
import org.junit.Test;

public class CrashDetectorTest {
    private static final long T0 = 1_760_000_000_000L;
    private static final double LAT = 35.0;
    private static final double LON = -80.0;
    private static final double G = CrashDetector.GRAVITY;

    private final CrashDetector detector = new CrashDetector();

    private CrashDetector.Result fix(long t, double speed) {
        return detector.onFix(T0 + t, speed, 5, LAT, LON);
    }

    /** One sample whose magnitude is gravity plus {@code beyond} m/s². */
    private void accel(long t, double beyond) {
        detector.onAccel(T0 + t, 0, 0, G + beyond);
    }

    /** Driving at 20 m/s (45 mph), a fix a second up to {@code untilMs}. */
    private void drive(long untilMs) {
        detector.setDriving(true);
        for (long t = 0; t <= untilMs; t += 1000) assertNull(fix(t, 20));
    }

    /** Stopped from {@code fromMs}, a fix a second; returns the first result. */
    private CrashDetector.Result stopFrom(long fromMs, long forMs) {
        CrashDetector.Result r = null;
        for (long t = fromMs; t <= fromMs + forMs; t += 1000) {
            CrashDetector.Result got = fix(t, 0.3);
            if (r == null) r = got;
        }
        return r;
    }

    // Impact then stop.

    @Test
    public void impactThenStopIsACrash() {
        drive(10_000);
        accel(10_500, 45);  // about 4.6 g
        assertTrue(detector.isPending());
        CrashDetector.Result r = stopFrom(13_000, 15_000);
        assertNotNull(r);
        assertFalse(detector.isPending());
        assertEquals(4.6, r.peakG, 1e-9);
        assertEquals(44.7, r.speedBeforeMph, 1e-9);
        assertEquals(T0 + 10_500, r.detectedAtMs);
        // Confirmed by the fix 10 s into the stop.
        assertEquals(T0 + 23_000, r.positionAtMs);
        assertEquals(LAT, r.lat, 1e-9);
        assertEquals(5.0, r.accuracyM, 1e-9);
    }

    @Test
    public void notConfirmedBeforeTenSecondsStopped() {
        drive(10_000);
        accel(10_500, 45);
        assertNull(stopFrom(13_000, 9_000));
        assertTrue(detector.isPending());
        assertNotNull(fix(23_000, 0.3));
    }

    @Test
    public void laterJoltsRaiseThePeak() {
        drive(10_000);
        accel(10_500, 45);
        accel(10_600, 70);
        CrashDetector.Result r = stopFrom(13_000, 10_000);
        assertNotNull(r);
        assertEquals(CrashDetector.round1(70 / G), r.peakG, 1e-9);
    }

    @Test
    public void speedBetweenStoppedAndStillStoppedKeepsTheHold() {
        drive(10_000);
        accel(10_500, 45);
        fix(12_000, 1.0);
        for (long t = 13_000; t < 22_000; t += 1000) assertNull(fix(t, 2.5));
        assertNotNull(fix(22_000, 2.5));
    }

    @Test
    public void bodyHasTheAgreedFields() throws Exception {
        drive(10_000);
        accel(10_500, 45);
        CrashDetector.Result r = stopFrom(13_000, 10_000);
        JSONObject body = r.toBody(true);
        assertTrue(body.getBoolean("auto"));
        assertEquals(44.7, body.getDouble("speed_before_mph"), 1e-9);
        assertEquals(4.6, body.getDouble("peak_g"), 1e-9);
        assertEquals(T0 + 10_500, body.getLong("detected_at"));
        JSONObject position = body.getJSONObject("position");
        assertEquals(LAT, position.getDouble("lat"), 1e-9);
        assertEquals(LON, position.getDouble("lon"), 1e-9);
        assertEquals(5.0, position.getDouble("accuracy"), 1e-9);
        assertEquals(T0 + 23_000, position.getLong("at"));
        assertFalse(r.toBody(false).getBoolean("auto"));
    }

    @Test
    public void keptCrashReadsBackTheSame() throws Exception {
        drive(10_000);
        accel(10_500, 45);
        CrashDetector.Result r = stopFrom(13_000, 10_000);
        CrashDetector.Result back = CrashDetector.Result.fromJson(new JSONObject(r.toJson().toString()));
        assertEquals(r.toBody(true).toString(), back.toBody(true).toString());
    }

    // Not crashes.

    @Test
    public void speedRecoveringMeansNoCrash() {
        drive(10_000);
        accel(10_500, 45);  // a pothole, or the phone hitting the floor
        fix(11_000, 18);
        fix(12_000, 19);
        assertFalse(detector.isPending());
        assertNull(stopFrom(13_000, 15_000));
    }

    @Test
    public void speedRecoveringDuringTheHoldMeansNoCrash() {
        drive(10_000);
        accel(10_500, 45);
        stopFrom(12_000, 5_000);  // stopped at a light
        assertNull(fix(18_000, 8));
        assertFalse(detector.isPending());
        assertNull(stopFrom(19_000, 15_000));
    }

    @Test
    public void noStopWithinTwentySecondsMeansNoCrash() {
        drive(10_000);
        accel(10_500, 45);
        // Slowing but never stopped within 20 s.
        for (long t = 11_000; t <= 30_000; t += 1000) fix(t, 4);
        assertNull(fix(31_000, 0.3));
        assertFalse(detector.isPending());
    }

    @Test
    public void impactWhileNotDrivingIsIgnored() {
        drive(10_000);
        detector.setDriving(false);
        accel(10_500, 60);
        assertFalse(detector.isPending());
    }

    @Test
    public void impactAtLowSpeedIsIgnored() {
        detector.setDriving(true);
        for (long t = 0; t <= 10_000; t += 1000) fix(t, 5);
        accel(10_500, 60);
        assertFalse(detector.isPending());
    }

    @Test
    public void impactAt22MphIsIgnoredWithSlowAtImpact() throws Exception {
        // 10 m/s ≈ 22 mph, below the 25 mph family rule.
        detector.setDriving(true);
        for (long t = 0; t <= 10_000; t += 1000) fix(t, 10);
        accel(10_500, 60);
        assertFalse(detector.isPending());
        JSONObject n = detector.takeIgnored();
        assertNotNull(n);
        assertEquals("slow_at_impact", n.getString("ignored"));
    }

    @Test
    public void impactAt27MphIsACrash() {
        // 12 m/s ≈ 27 mph, above the 25 mph family rule.
        detector.setDriving(true);
        for (long t = 0; t <= 10_000; t += 1000) fix(t, 12);
        accel(10_500, 60);
        assertTrue(detector.isPending());
        CrashDetector.Result r = stopFrom(13_000, 15_000);
        assertNotNull(r);
        assertFalse(detector.isPending());
    }

    @Test
    public void fastSpeedMustBeRecent() {
        detector.setDriving(true);
        fix(0, 20);
        for (long t = 1000; t <= 12_000; t += 1000) fix(t, 4);
        accel(12_000, 60);  // the last fast fix was 12 s ago
        assertFalse(detector.isPending());
    }

    @Test
    public void drivingWithNoFixYetIsNotArmed() {
        detector.setDriving(true);
        accel(0, 60);
        assertFalse(detector.isPending());
    }

    // Spike and sustained.

    @Test
    public void singleSpikeBelowFourGIsNotAnImpact() {
        drive(10_000);
        accel(10_500, 38);
        assertFalse(detector.isPending());
    }

    @Test
    public void singleFourGSpikeIsAnImpact() {
        drive(10_000);
        accel(10_500, 39);
        assertTrue(detector.isPending());
    }

    @Test
    public void sustainedSofterJoltIsNeverAnImpact() {
        // A bag dropped in the footwell reads like this; it must not siren.
        drive(10_000);
        accel(10_500, 26);
        accel(10_520, 27);
        accel(10_540, 26);
        accel(10_560, 28);
        accel(10_580, 25);
        assertFalse(detector.isPending());
    }

    @Test
    public void sustainedSofterJoltSpreadOverTimeIsNot() {
        drive(10_000);
        accel(10_500, 26);
        accel(10_560, 27);
        accel(10_620, 26);
        assertFalse(detector.isPending());
    }

    // Debounce.

    @Test
    public void secondCrashWithinTwoMinutesIsNotReported() {
        drive(10_000);
        accel(10_500, 45);
        assertNotNull(stopFrom(13_000, 10_000));
        // Moving again, then another hit a minute after the first.
        for (long t = 60_000; t <= 70_000; t += 1000) fix(t, 20);
        accel(70_500, 45);
        assertFalse(detector.isPending());
    }

    @Test
    public void crashAfterTwoMinutesIsReportedAgain() {
        drive(10_000);
        accel(10_500, 45);
        assertNotNull(stopFrom(13_000, 10_000));
        for (long t = 125_000; t <= 131_000; t += 1000) fix(t, 20);
        accel(131_000, 45);
        assertTrue(detector.isPending());
        assertNotNull(stopFrom(133_000, 10_000));
    }

    @Test
    public void discardedImpactDoesNotHoldBackARealOne() {
        drive(10_000);
        accel(10_500, 45);
        fix(11_000, 20);  // a pothole: dropped
        accel(11_500, 50);
        assertTrue(detector.isPending());
        assertNotNull(stopFrom(14_000, 10_000));
    }

    // GPS without speed.

    @Test
    public void fixWithoutSpeedNeitherArmsNorConfirms() {
        detector.setDriving(true);
        for (long t = 0; t <= 10_000; t += 1000) {
            assertNull(detector.onFix(T0 + t, Double.NaN, 5, LAT, LON));
        }
        accel(10_500, 60);
        assertFalse(detector.isPending());

        drive(20_000);
        accel(20_500, 60);
        assertTrue(detector.isPending());
        // Speedless fixes after the impact count for nothing: no stop is
        // seen, so the candidate runs out 20 s after the impact.
        for (long t = 21_000; t <= 40_000; t += 1000) {
            assertNull(detector.onFix(T0 + t, Double.NaN, 5, LAT, LON));
            assertTrue(detector.isPending());
        }
        assertNull(detector.onFix(T0 + 41_000, Double.NaN, 5, LAT, LON));
        assertFalse(detector.isPending());
        assertNull(stopFrom(42_000, 10_000));
    }

    @Test
    public void speedlessFixesInTheHoldDoNotCount() {
        drive(10_000);
        accel(10_500, 45);
        fix(12_000, 0.3);
        for (long t = 13_000; t <= 22_000; t += 1000) {
            assertNull(detector.onFix(T0 + t, Double.NaN, 5, LAT, LON));
        }
        // Ten seconds stopped, but only one fix with speed so far.
        assertTrue(detector.isPending());
        assertNotNull(fix(23_000, 0.3));
    }

    @Test
    public void coarseFixIsNotTrusted() {
        drive(10_000);
        accel(10_500, 45);
        detector.onFix(T0 + 11_000, 30, 80, LAT, LON);  // a network fix's wild speed
        assertTrue(detector.isPending());
    }

    @Test
    public void stopWithNoFixesAfterIsGivenUp() {
        drive(10_000);
        accel(10_500, 45);
        fix(12_000, 0.3);
        // Nothing for half a minute, then the accelerometer ticks on.
        accel(12_000 + CrashDetector.HOLD_MS + CrashDetector.HOLD_GRACE_MS + 1, 0);
        assertFalse(detector.isPending());
    }

    // A crash that takes the GPS with it.

    @Test
    public void aHardImpactWithNoFixAfterItIsStillACrash() {
        drive(10_000);
        accel(10_500, 45);  // about 4.6 g, and then the GPS goes quiet
        assertNull(detector.onAccel(T0 + 25_000, 0, 0, G));
        CrashDetector.Result r = detector.onAccel(T0 + 31_000, 0, 0, G);
        assertNotNull(r);
        assertEquals(4.6, r.peakG, 1e-9);
        assertEquals(T0 + 10_500, r.detectedAtMs);
        assertEquals(LAT, r.lat, 1e-9);  // the last place known before the impact
        assertFalse(detector.isPending());
    }

    @Test
    public void aSoftImpactWithNoFixAfterItIsNot() {
        drive(10_000);
        for (long t = 10_500; t <= 10_560; t += 20) accel(t, 27);  // ~2.7 g held: a jolt, not a 4 g hit
        assertFalse(detector.isPending());
        assertNull(detector.onAccel(T0 + 31_000, 0, 0, G));
        assertFalse(detector.isPending());
    }

    @Test
    public void aHardImpactWithTheCarDrivingOnIsNot() {
        drive(10_000);
        accel(10_500, 45);  // a pothole, or the phone dropped
        assertNull(fix(12_000, 20));
        assertNull(detector.onAccel(T0 + 31_000, 0, 0, G));
        assertFalse(detector.isPending());
    }

    // Drops and a GPS that was never steady (Jordan's tablet, 2026-11-09).

    /** {@code ms} of free fall ending just before {@code t}, sampled at 50 Hz. */
    private void fall(long t, long ms) {
        for (long s = t - ms; s < t; s += 20) detector.onAccel(T0 + s, 0, 0, 0.5);
    }

    @Test
    public void aDeviceDroppedInTheCarThenAStopIsNotACrash() {
        drive(10_000);
        fall(10_500, 300);       // slid off a lap: ~45 cm of fall
        accel(10_500, 60);       // and lands hard on the floor
        assertFalse(detector.isPending());
        assertNull(stopFrom(13_000, 15_000));  // a red light right after
    }

    @Test
    public void aDropThenTheGpsGoingQuietIsNotACrash() {
        drive(10_000);
        fall(10_500, 200);
        accel(10_500, 50);
        assertNull(detector.onAccel(T0 + 31_000, 0, 0, G));
        assertFalse(detector.isPending());
    }

    @Test
    public void aMomentOfLowReadingTooShortForAFallIsStillAnImpact() {
        drive(10_000);
        fall(10_500, 40);        // two samples: a bounce, not a fall
        accel(10_500, 45);
        assertTrue(detector.isPending());
        assertNotNull(stopFrom(13_000, 15_000));
    }

    @Test
    public void aCrashLongAfterAnEarlierDropIsStillACrash() {
        drive(10_000);
        fall(5_000, 300);
        accel(5_000, 50);        // dropped earlier in the drive
        assertFalse(detector.isPending());
        accel(10_500, 45);       // the real hit, no fall before it
        assertTrue(detector.isPending());
        assertNotNull(stopFrom(13_000, 15_000));
    }

    @Test
    public void quietGpsAfterAJoltSaysNothingWhenTheGpsWasPatchyBefore() {
        detector.setDriving(true);
        // Trusted fixes every 4 s: armed, but not a steady GPS.
        for (long t = 0; t <= 8_000; t += 4_000) assertNull(fix(t, 20));
        accel(9_000, 45);
        assertTrue(detector.isPending());
        assertNull(detector.onAccel(T0 + 31_000, 0, 0, G));
        assertFalse(detector.isPending());
    }

    @Test
    public void patchyGpsCanStillConfirmACrashByTheStop() {
        detector.setDriving(true);
        for (long t = 0; t <= 8_000; t += 4_000) assertNull(fix(t, 20));
        accel(9_000, 45);
        assertNotNull(stopFrom(12_000, 15_000));
    }

    // What a crash, and a hit let go, carry for working out false alarms.

    @Test
    public void aCrashCarriesWhatItWasDecidedOn() throws Exception {
        drive(10_000);
        accel(10_480, 0.2);
        accel(10_500, 45);
        accel(10_520, 30);
        CrashDetector.Result r = stopFrom(13_000, 15_000);
        JSONObject d = r.diagnostics;
        assertEquals("stop", d.getString("confirmed_by"));
        assertEquals(4.6, d.getDouble("first_g"), 1e-9);
        assertTrue(d.getBoolean("gps_steady"));
        assertEquals(-1, d.getLong("fall_ms"));
        assertEquals(2_500, d.getLong("stopped_at_ms"));
        // The spike is in the trace at 0 ms, the one after it at +20 ms.
        org.json.JSONArray before = d.getJSONArray("accel_before");
        assertEquals(0, before.getJSONArray(before.length() - 1).getLong(0));
        assertEquals(20, d.getJSONArray("accel_after").getJSONArray(0).getLong(0));
        // Fixes from 10 s before (each [ms, speed, accuracy]) and the stop after.
        assertEquals(20.0, d.getJSONArray("fixes_before").getJSONArray(0).getDouble(1), 1e-9);
        assertEquals(2_500, d.getJSONArray("fixes_after").getJSONArray(0).getLong(0));
        // It goes to the server, and survives the app restarting mid-countdown.
        assertEquals("stop", r.toBody(true).getJSONObject("diagnostics").getString("confirmed_by"));
        CrashDetector.Result back = CrashDetector.Result.fromJson(new JSONObject(r.toJson().toString()));
        assertEquals("stop", back.diagnostics.getString("confirmed_by"));
    }

    @Test
    public void aCrashThatTookTheGpsSaysSo() throws Exception {
        drive(10_000);
        accel(10_500, 45);
        CrashDetector.Result r = detector.onAccel(T0 + 31_000, 0, 0, G);
        assertEquals("gps_lost", r.diagnostics.getString("confirmed_by"));
        assertFalse(r.diagnostics.getBoolean("fix_after_impact"));
    }

    @Test
    public void aDropIsKeptAsAHitLetGo() throws Exception {
        drive(10_000);
        fall(10_500, 300);
        accel(10_500, 60);
        JSONObject n = detector.takeIgnored();
        assertEquals("drop", n.getString("ignored"));
        assertTrue(n.getLong("fall_ms") >= 280);
        assertNull(detector.takeIgnored());  // once
    }

    @Test
    public void aHitTheCarDroveOnFromIsKeptAsAHitLetGo() throws Exception {
        drive(10_000);
        accel(10_500, 45);
        fix(12_000, 20);
        JSONObject n = detector.takeIgnored();
        assertEquals("drove_on", n.getString("ignored"));
        assertTrue(n.isNull("confirmed_by"));
    }

    @Test
    public void aCrashWithPatchyGpsThatNeverStoppedIsKeptAsNoStop() throws Exception {
        detector.setDriving(true);
        for (long t = 0; t <= 8_000; t += 4_000) fix(t, 20);
        accel(9_000, 45);
        detector.onAccel(T0 + 31_000, 0, 0, G);
        JSONObject n = detector.takeIgnored();
        assertEquals("no_stop", n.getString("ignored"));
        assertFalse(n.getBoolean("gps_steady"));
    }

    // Speed at impact: newest, not top.

    @Test
    public void topSpeedNotRecentIsIgnoredAsSlowAtImpact() throws Exception {
        // 20 m/s at t=0, then 10 m/s (22 mph) for the last 10 s: too slow to
        // arm now, but fast enough to have alerted under the old rule.
        detector.setDriving(true);
        fix(0, 20);
        for (long t = 1_000; t <= 10_000; t += 1_000) fix(t, 10);
        accel(10_500, 60);
        assertFalse(detector.isPending());
        JSONObject n = detector.takeIgnored();
        assertNotNull(n);
        assertEquals("slow_at_impact", n.getString("ignored"));
    }

    @Test
    public void aFiveGHitAtWalkingSpeedIsIgnoredWithoutARecord() {
        // Only 1-3 m/s in the last 10 s: the old rule would not have alerted
        // on this hit either, so there is nothing to keep as a slow hit.
        detector.setDriving(true);
        for (long t = 0; t <= 10_000; t += 1_000) fix(t, 1 + (t / 1_000) % 3);
        assertNull(detector.onAccel(T0 + 10_500, 0, 0, 6 * G));  // 5 g beyond gravity
        assertFalse(detector.isPending());
        assertNull(detector.takeIgnored());
    }

    @Test
    public void speedAtImpactEqualsCrashMinimumIsArmed() {
        // 11.18 m/s ≈ 25 mph, exactly the family threshold.
        detector.setDriving(true);
        for (long t = 0; t <= 10_000; t += 1_000) fix(t, 11.18);
        accel(10_500, 60);
        assertTrue(detector.isPending());
        CrashDetector.Result r = stopFrom(13_000, 15_000);
        assertNotNull(r);
        assertFalse(detector.isPending());
    }

    @Test
    public void speedAtImpactJustBelowCrashMinimumIsIgnored() throws Exception {
        // 11.1 m/s ≈ 24.8 mph, just under the 25 mph family rule.
        detector.setDriving(true);
        for (long t = 0; t <= 10_000; t += 1_000) fix(t, 11.1);
        accel(10_500, 60);
        assertFalse(detector.isPending());
        JSONObject n = detector.takeIgnored();
        assertNotNull(n);
        assertEquals("slow_at_impact", n.getString("ignored"));
    }

    @Test
    public void diagnosticsIncludeSpeedAtImpactMph() throws Exception {
        detector.setDriving(true);
        for (long t = 0; t <= 10_000; t += 1_000) fix(t, 20);
        accel(10_500, 45);
        CrashDetector.Result r = stopFrom(13_000, 15_000);
        assertNotNull(r);
        JSONObject d = r.diagnostics;
        assertEquals(20.0, d.getJSONArray("fixes_before").getJSONArray(0).getDouble(1), 1e-9);
        // speed_at_impact_mph matches speed_before_mph when the newest fix is the same as top.
        assertEquals(r.speedBeforeMph, d.getDouble("speed_at_impact_mph"), 1e-9);
    }
}
