package com.jarvisos.app;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;

import java.util.ArrayList;
import java.util.List;

import org.json.JSONObject;
import org.junit.Test;

public class DrivingMonitorTest {
    private static final long T0 = 1_760_000_000_000L;
    private static final double LAT = 35.0;
    private static final double LON = -80.0;
    private static final double M_PER_DEG_LAT = 111_194.9;

    private final DrivingMonitor monitor = new DrivingMonitor();

    private static double latFor(double meters) {
        return LAT + meters / M_PER_DEG_LAT;
    }

    private List<DrivingMonitor.Event> fix(long t, double speed, double meters,
                                           double acc, double speedAcc, boolean screen) {
        return monitor.onFix(T0 + t, speed, acc, speedAcc, latFor(meters), LON, screen);
    }

    private List<DrivingMonitor.Event> fix(long t, double speed, double meters) {
        return fix(t, speed, meters, 5, Double.NaN, false);
    }

    /** Three trusted moving fixes and 100 m from the origin arm the monitor. */
    private void confirmDrive() {
        for (int i = 0; i <= 6; i++) {
            assertTrue(fix(i * 1000L, 20, i * 20.0).isEmpty());
        }
    }

    private static List<String> types(List<DrivingMonitor.Event> events) {
        List<String> out = new ArrayList<>();
        for (DrivingMonitor.Event e : events) out.add(e.type);
        return out;
    }

    // False positives from a stationary phone.

    @Test
    public void stationaryIndoorSpeedBurstsProduceNoEvents() {
        // Noah's tablet: 35.9 -> 0 -> 45.5 mph inside 15 m, 51.3 -> 13.7 mph
        // moving 3.5 m, 136.9 -> 42.6 mph, 0 -> 94.2 mph, all indoors.
        assertTrue(fix(0, 16.05, 0).isEmpty());
        assertTrue(fix(1_000, 0, 5).isEmpty());
        assertTrue(fix(2_000, 20.34, 15).isEmpty());
        assertTrue(fix(10_000, 22.93, 50).isEmpty());
        assertTrue(fix(11_600, 6.12, 53.5).isEmpty());
        assertTrue(fix(20_000, 61.2, 60).isEmpty());
        assertTrue(fix(21_000, 19.04, 60).isEmpty());
        assertTrue(fix(30_000, 0, 70).isEmpty());
        assertTrue(fix(31_000, 42.12, 70).isEmpty());
        assertTrue(monitor.finish().isEmpty());
    }

    @Test
    public void impossibleSpeedAndPoorSpeedAccuracyAreNotTrusted() {
        assertTrue(fix(0, 61.2, 0, 5, 1.0, false).isEmpty());
        assertTrue(fix(1_000, 61.2, 30, 5, 1.0, false).isEmpty());
        assertTrue(fix(2_000, 20, 60, 5, 3.0, false).isEmpty());
        assertTrue(fix(3_000, 20, 90, 5, 3.0, false).isEmpty());
    }

    // Confirmed drive, then real harsh events.

    @Test
    public void realHardBrakeWithAccelerometerCorroborationIsReported() {
        confirmDrive();
        assertTrue(fix(7_000, 20, 140).isEmpty());
        // A flat phone in a mount: gravity on Z, 5 m/s^2 horizontally while braking.
        for (long t = -2_000; t < 7_000; t += 20) monitor.onAccel(T0 + t, 0, 0, 9.81);
        for (long t = 7_000; t <= 8_000; t += 20) monitor.onAccel(T0 + t, 5, 0, 9.81);
        List<DrivingMonitor.Event> events = fix(8_000, 16, 158);
        assertEquals(List.of("hard_brake"), types(events));
        assertEquals(20, events.get(0).fromMps, 1e-9);
        assertEquals(16, events.get(0).toMps, 1e-9);
    }

    @Test
    public void tiltedPhoneStillCorroboratesAHardBrake() {
        confirmDrive();
        assertTrue(fix(7_000, 20, 140).isEmpty());
        // Portrait: gravity on Y, braking acceleration along Z, still horizontal.
        for (long t = -2_000; t < 7_000; t += 20) monitor.onAccel(T0 + t, 0, 9.81, 0);
        for (long t = 7_000; t <= 8_000; t += 20) monitor.onAccel(T0 + t, 0, 9.81, 5);
        assertEquals(List.of("hard_brake"), types(fix(8_000, 16, 158)));
    }

    @Test
    public void gpsBrakeWithoutImuCorroborationIsSuppressed() {
        confirmDrive();
        assertTrue(fix(7_000, 20, 140).isEmpty());
        // The phone is flat and stationary: no horizontal acceleration at all.
        for (long t = -2_000; t <= 8_000; t += 20) monitor.onAccel(T0 + t, 0, 0, 9.81);
        assertTrue(fix(8_000, 16, 158).isEmpty());
    }

    @Test
    public void aVerticalPotholeDoesNotCorroborateABrake() {
        confirmDrive();
        assertTrue(fix(7_000, 20, 140).isEmpty());
        for (long t = -2_000; t < 7_000; t += 20) monitor.onAccel(T0 + t, 0, 0, 9.81);
        // A pothole jumps the vertical axis only; horizontal acceleration stays zero.
        for (long t = 7_000; t <= 7_200; t += 20) monitor.onAccel(T0 + t, 0, 0, 17.81);
        for (long t = 7_220; t <= 8_000; t += 20) monitor.onAccel(T0 + t, 0, 0, 9.81);
        assertTrue(fix(8_000, 16, 158).isEmpty());
    }

    @Test
    public void physicallyImpossibleChangesAreRejectedDuringARealDrive() {
        confirmDrive();
        assertTrue(fix(7_000, 20, 140).isEmpty());
        // Bad reported speed accuracy: the change is not trusted.
        assertTrue(fix(8_000, 16, 158, 5, 3.0, false).isEmpty());
        // A 16 m/s^2 brake is above the physical bound.
        assertTrue(fix(9_000, 0, 190).isEmpty());
        // A 20 m/s^2 launch is above the physical bound.
        assertTrue(fix(10_000, 20, 200).isEmpty());
    }

    @Test
    public void gpsOnlyFallbackStillWorks() {
        confirmDrive();
        assertTrue(fix(7_000, 20, 140).isEmpty());
        // No accelerometer samples at all: GPS alone decides.
        assertEquals(List.of("hard_brake"), types(fix(8_000, 16, 158)));
    }

    @Test
    public void brakeAtThresholdIsReported() {
        confirmDrive();
        fix(7_000, 20, 140);
        assertEquals(List.of("hard_brake"), types(fix(8_000, 16.5, 158.25)));
    }

    @Test
    public void gentleBrakeIsNot() {
        confirmDrive();
        fix(7_000, 20, 140);
        assertTrue(fix(8_000, 17, 157).isEmpty());
    }

    @Test
    public void brakeFromACrawlIsNot() {
        // A long, slow drive arms the monitor, but a stop from 6.9 m/s is below
        // the brake-from threshold.
        for (int i = 0; i <= 15; i++) fix(i * 1000L, 6.9, i * 6.9);
        fix(16_000, 6.9, 110.4);
        assertTrue(fix(17_000, 0, 113.9).isEmpty());
    }

    @Test
    public void brakeAcrossAGapIsNot() {
        confirmDrive();
        fix(7_000, 25, 140);
        assertTrue(fix(10_500, 10, 200).isEmpty());
    }

    @Test
    public void fixesTooCloseTogetherAreNotCompared() {
        confirmDrive();
        fix(7_000, 25, 140);
        assertTrue(fix(7_400, 20, 148).isEmpty());
    }

    @Test
    public void imprecisePairIsNotCompared() {
        confirmDrive();
        fix(7_000, 25, 140, 25, Double.NaN, false);
        assertTrue(fix(8_000, 15, 155, 5, Double.NaN, false).isEmpty());
        fix(9_000, 25, 180, 5, Double.NaN, false);
        assertTrue(fix(10_000, 15, 195, 21, Double.NaN, false).isEmpty());
    }

    @Test
    public void fixWithoutSpeedIsSkipped() {
        confirmDrive();
        fix(7_000, 25, 140);
        assertTrue(fix(7_500, Double.NaN, 150).isEmpty());
        // Compared with the last fix that had a speed.
        assertEquals(List.of("hard_brake"), types(fix(8_500, 19.5, 160)));
    }

    @Test
    public void oneBrakePerTenSeconds() {
        confirmDrive();
        fix(7_000, 30, 140);
        assertEquals(1, fix(8_000, 25, 155).size());
        assertTrue(fix(9_000, 20, 175).isEmpty());
        assertTrue(fix(16_000, 25, 195).isEmpty());
        assertTrue(fix(17_000, 20, 215).isEmpty());
        assertEquals(List.of("hard_brake"), types(fix(18_000, 15, 230)));
    }

    // Rapid acceleration.

    @Test
    public void rapidAccelIsReported() {
        confirmDrive();
        fix(7_000, 2, 140);
        List<DrivingMonitor.Event> events = fix(8_000, 7, 144.5);
        assertEquals(List.of("rapid_accel"), types(events));
        assertEquals(2, events.get(0).fromMps, 1e-9);
    }

    @Test
    public void accelEndingSlowIsNot() {
        confirmDrive();
        fix(7_000, 0, 140);
        assertTrue(fix(8_000, 3.5, 141.75).isEmpty());
    }

    @Test
    public void oneAccelPerTenSeconds() {
        confirmDrive();
        fix(7_000, 1, 140);
        assertEquals(1, fix(8_000, 7, 144).size());
        assertTrue(fix(9_000, 12, 149).isEmpty());
        fix(15_000, 12, 160);
        assertTrue(fix(16_000, 19, 167).isEmpty());
        fix(24_500, 19, 175);
        assertEquals(List.of("rapid_accel"), types(fix(25_500, 26, 182)));
    }

    // High speed.

    @Test
    public void highSpeedNeedsTenSecondsAndARealDrive() {
        confirmDrive();
        for (int s = 7; s < 17; s++) assertTrue(fix(s * 1000L, 36, 120 + (s - 6) * 36.0).isEmpty());
        List<DrivingMonitor.Event> events = fix(17_000, 36, 120 + 11 * 36.0);
        assertEquals(List.of("high_speed"), types(events));
        assertEquals(80.5, DrivingMonitor.mph(events.get(0).speedMps), 1e-9);
    }

    @Test
    public void impreciseSpeedDoesNotCount() {
        confirmDrive();
        for (int s = 7; s <= 20; s++) {
            assertTrue(fix(s * 1000L, 40, 120 + (s - 6) * 40.0, 50, Double.NaN, false).isEmpty());
        }
    }

    // Phone use.

    /** Ease from the drive's 20 m/s to 15 m/s without a harsh-event pair. */
    private void settleToPhoneUseSpeed() {
        assertTrue(fix(7_000, 20, 140).isEmpty());
        assertTrue(fix(8_000, 17, 156.5).isEmpty());
        assertTrue(fix(9_000, 15, 172).isEmpty());
    }

    @Test
    public void phoneUseLastingFifteenSecondsIsReportedWhenItEnds() {
        confirmDrive();
        settleToPhoneUseSpeed();
        for (int s = 10; s <= 29; s++) {
            assertTrue(fix(s * 1000L, 15, 172 + (s - 9) * 15.0, 5, Double.NaN, true).isEmpty());
        }
        List<DrivingMonitor.Event> events = fix(30_000, 15, 487, 5, Double.NaN, false);
        assertEquals(List.of("phone_use"), types(events));
        DrivingMonitor.Event e = events.get(0);
        assertEquals(T0 + 10_000, e.atMs);
        assertEquals(19_000, e.durationMs);
    }

    @Test
    public void shortPhoneUseIsNot() {
        confirmDrive();
        settleToPhoneUseSpeed();
        for (int s = 10; s <= 19; s++) fix(s * 1000L, 15, 172 + (s - 9) * 15.0, 5, Double.NaN, true);
        assertTrue(fix(20_000, 15, 337, 5, Double.NaN, false).isEmpty());
    }

    @Test
    public void phoneUseWhileStoppedIsNot() {
        confirmDrive();
        for (int s = 7; s <= 37; s++) {
            assertTrue(fix(s * 1000L, 2, 120, 5, Double.NaN, true).isEmpty());
        }
        assertTrue(monitor.finish().isEmpty());
    }

    @Test
    public void stoppingEndsTheStretch() {
        confirmDrive();
        settleToPhoneUseSpeed();
        for (int s = 10; s <= 25; s++) fix(s * 1000L, 15, 172 + (s - 9) * 15.0, 5, Double.NaN, true);
        // More than 3 s on, so the slowdown is not also judged a hard brake.
        assertEquals(List.of("phone_use"), types(
                fix(26_500, 1, 300, 5, Double.NaN, true)));
    }

    @Test
    public void openStretchIsReportedWhenDrivingEnds() {
        confirmDrive();
        settleToPhoneUseSpeed();
        for (int s = 10; s <= 25; s++) fix(s * 1000L, 15, 172 + (s - 9) * 15.0, 5, Double.NaN, true);
        List<DrivingMonitor.Event> events = monitor.finish();
        assertEquals(List.of("phone_use"), types(events));
        assertEquals(15_000, events.get(0).durationMs);
        assertTrue(monitor.finish().isEmpty());
    }

    @Test
    public void aGapEndsTheStretch() {
        confirmDrive();
        settleToPhoneUseSpeed();
        for (int s = 10; s <= 25; s++) fix(s * 1000L, 15, 172 + (s - 9) * 15.0, 5, Double.NaN, true);
        List<DrivingMonitor.Event> events = fix(40_000, 15, 500, 5, Double.NaN, false);
        assertEquals(List.of("phone_use"), types(events));
        assertEquals(15_000, events.get(0).durationMs);
    }

    @Test
    public void fixWithoutSpeedCarriesButCannotStart() {
        confirmDrive();
        for (int s = 7; s <= 22; s++) {
            assertTrue(fix(s * 1000L, Double.NaN, 120, 5, Double.NaN, true).isEmpty());
        }
        fix(30_000, 15, 120, 5, Double.NaN, true);
        for (int s = 31; s <= 46; s++) {
            fix(s * 1000L, Double.NaN, 120 + (s - 30) * 15.0, 30, Double.NaN, true);
        }
        assertEquals(List.of("phone_use"), types(monitor.finish()));
    }

    // The posted body.

    @Test
    public void bodyHasTheActivityShape() throws Exception {
        confirmDrive();
        fix(7_000, 20, 140);
        JSONObject body = fix(8_000, 10, 155).get(0).toBody();
        assertEquals("driving", body.getString("feature"));
        assertEquals("hard_brake", body.getString("event"));
        assertEquals("", body.getString("item"));
        JSONObject detail = body.getJSONObject("detail");
        assertEquals(T0 + 8_000, detail.getLong("at"));
        assertEquals(latFor(155), detail.getDouble("lat"), 1e-9);
        assertEquals(LON, detail.getDouble("lon"), 1e-9);
        assertEquals(22.4, detail.getDouble("speed_mph"), 1e-9);
        assertEquals(44.7, detail.getDouble("from_mph"), 1e-9);
        assertEquals(22.4, detail.getDouble("to_mph"), 1e-9);
        assertFalse(detail.has("duration_s"));
    }

    @Test
    public void phoneUseBodyHasDurationAndNoSpeedChange() throws Exception {
        confirmDrive();
        settleToPhoneUseSpeed();
        for (int s = 10; s <= 29; s++) {
            fix(s * 1000L, s == 14 ? 20 : 15, 172 + (s - 9) * 15.0, 5, Double.NaN, true);
        }
        JSONObject detail = monitor.finish().get(0).toBody().getJSONObject("detail");
        assertEquals(19, detail.getLong("duration_s"));
        assertEquals(44.7, detail.getDouble("speed_mph"), 1e-9);
        assertFalse(detail.has("from_mph"));
        assertFalse(detail.has("to_mph"));
    }
}
