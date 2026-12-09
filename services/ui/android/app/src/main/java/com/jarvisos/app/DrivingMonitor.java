package com.jarvisos.app;

import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Deque;
import java.util.List;

import org.json.JSONObject;

/**
 * Driving events noticed on the phone from its GPS fixes while it is in
 * driving mode: hard braking, rapid acceleration, sustained high speed and
 * phone use at speed.
 *
 * A drive must first prove itself: at least three trusted moving fixes and
 * about 100 m from where it started. Until then, no event can fire. A harsh
 * event then needs two precise GPS fixes close together (0.5 to 3 s) with
 * displacement that matches their speeds, a physically possible speed change,
 * a trusted speed accuracy, and -- when the accelerometer is running -- a
 * horizontal acceleration that agrees with the claimed change. Without that
 * last check, a stationary tablet's Doppler spikes read as hard braking and
 * rapid acceleration all night.
 *
 * The accelerometer is already collected at 50 Hz for {@link CrashDetector};
 * here its gravity component is low-pass filtered away, so the check works
 * whichever way the phone is tilted in its mount.
 *
 * Fed with plain numbers, so the rules are tested without Android.
 */
final class DrivingMonitor {
    static final double MPS_TO_MPH = 2.2369362920544;
    /** About 7.8 mph gained or lost per second (Life360's threshold). */
    static final double HARSH_MPS2 = 3.5;
    /** About 1.22 g: a harder braking change is a GPS glitch, not a car. */
    static final double MAX_BRAKE_MPS2 = 12.0;
    /** About 1.02 g: a harder acceleration change is a GPS glitch, not a car. */
    static final double MAX_ACCEL_MPS2 = 10.0;
    /** 130 mph. */
    static final double MAX_PLAUSIBLE_SPEED_MPS = 58.0;
    static final long PAIR_MIN_MS = 500L;
    static final long PAIR_MAX_MS = 3_000L;
    static final double PAIR_MAX_ACCURACY_M = 20.0;
    /** A reported speed accuracy worse than this (about 5.6 mph) is noise. */
    static final double PAIR_MAX_SPEED_ACCURACY_MPS = 2.5;
    /** A brake counts only from a real driving speed (about 16 mph), not a crawl. */
    static final double BRAKE_FROM_MIN_MPS = 7.0;
    /** An acceleration counts only once it reaches about 15 mph. */
    static final double ACCEL_TO_MIN_MPS = 6.7;
    /** At most one brake (and one acceleration) per this long: one stop is one event. */
    static final long HARSH_DEBOUNCE_MS = 10_000L;
    /** 80 mph. */
    static final double HIGH_SPEED_MPS = 35.76;
    /** 75 mph: below this a new high speed episode can start. */
    static final double HIGH_SPEED_REARM_MPS = 33.5;
    static final long HIGH_SPEED_SUSTAIN_MS = 10_000L;
    /** About 10 mph: slower is a stop or a car park, where using the phone is fine. */
    static final double PHONE_USE_MIN_MPS = 4.5;
    static final long PHONE_USE_MIN_MS = 15_000L;
    /** Fixes further apart than this break a stretch: what happened between is not known. */
    static final long MAX_GAP_MS = 10_000L;
    /** A drive is not armed until it has moved this far from its origin. */
    static final double DRIVE_CONFIRM_DISTANCE_M = 100.0;
    /** ... and has this many trusted fixes at about 10 mph or more. */
    static final double DRIVE_CONFIRM_MIN_SPEED_MPS = 4.5;
    static final int DRIVE_CONFIRM_FIXES = 3;
    /** About 0.15 g of smoothed horizontal acceleration must agree with a harsh event. */
    static final double ACCEL_CORROBORATE_MPS2 = 1.5;
    static final long ACCEL_FRESH_MS = 2_000L;
    static final long ACCEL_SMOOTH_WINDOW_MS = 200L;
    static final long ACCEL_KEEP_MS = 4_000L;
    /** Low-pass at about 50 Hz: tau of a second, so tilt adapts but braking survives. */
    static final double GRAVITY_ALPHA = 0.02;

    /** One noticed event, as posted to /api/activity. */
    static final class Event {
        final String type;
        final long atMs;
        final double lat;
        final double lon;
        final double speedMps;
        /** NaN unless the event is a change of speed. */
        final double fromMps;
        final double toMps;
        /** Negative unless the event lasts (phone use). */
        final long durationMs;

        Event(String type, long atMs, double lat, double lon, double speedMps,
              double fromMps, double toMps, long durationMs) {
            this.type = type;
            this.atMs = atMs;
            this.lat = lat;
            this.lon = lon;
            this.speedMps = speedMps;
            this.fromMps = fromMps;
            this.toMps = toMps;
            this.durationMs = durationMs;
        }

        /** {feature:"driving", event, item:"", detail:{at, lat, lon, speed_mph, from_mph?, to_mph?, duration_s?}} */
        JSONObject toBody() throws Exception {
            JSONObject detail = new JSONObject();
            detail.put("at", atMs);
            detail.put("lat", lat);
            detail.put("lon", lon);
            detail.put("speed_mph", mph(speedMps));
            if (!Double.isNaN(fromMps)) detail.put("from_mph", mph(fromMps));
            if (!Double.isNaN(toMps)) detail.put("to_mph", mph(toMps));
            if (durationMs >= 0) detail.put("duration_s", Math.round(durationMs / 1000.0));
            JSONObject body = new JSONObject();
            body.put("feature", "driving");
            body.put("event", type);
            body.put("item", "");
            body.put("detail", detail);
            return body;
        }
    }

    static double mph(double mps) {
        return Math.round(mps * MPS_TO_MPH * 10.0) / 10.0;
    }

    // The previous fix with a speed, for braking and acceleration.
    private boolean hasPrev;
    private long prevAt;
    private double prevSpeed;
    private double prevLat;
    private double prevLon;
    private boolean prevTrusted;
    private long lastBrakeAt = Long.MIN_VALUE / 2;
    private long lastAccelAt = Long.MIN_VALUE / 2;

    // Where this drive began, and whether it has proved itself yet.
    private boolean hasOrigin;
    private double originLat;
    private double originLon;
    private int confirmMovingFixes;
    private boolean driveConfirmed;

    // High speed: the start of the current run above 80 mph, and whether this
    // episode was already reported.
    private long highSince = -1L;
    private long highLastAt = -1L;
    private boolean highReported;

    // Phone use: the open stretch, if any.
    private long useSince = -1L;
    private long useLastAt = -1L;
    private double useLat;
    private double useLon;
    private double useTopSpeed;

    // Accelerometer: gravity estimate and smoothed horizontal linear acceleration.
    private boolean hasGravity;
    private long lastAccelSampleAt;
    private double gravityX;
    private double gravityY;
    private double gravityZ;
    private final Deque<double[]> accelWindow = new ArrayDeque<>();
    private final Deque<double[]> accelHistory = new ArrayDeque<>();

    /**
     * One fix while driving, without a reported speed accuracy. Kept for
     * callers and tests that do not have one.
     */
    List<Event> onFix(long timeMs, double speedMps, double accuracyM, double lat, double lon,
                      boolean screenInteractive) {
        return onFix(timeMs, speedMps, accuracyM, Double.NaN, lat, lon, screenInteractive);
    }

    /**
     * One fix while driving. {@code speedMps} is NaN when the fix has none.
     * Returns the events it completes, usually none.
     */
    List<Event> onFix(long timeMs, double speedMps, double accuracyM, double speedAccuracyMps,
                      double lat, double lon, boolean screenInteractive) {
        List<Event> out = new ArrayList<>();
        boolean hasSpeed = !Double.isNaN(speedMps);
        boolean hasCoords = !Double.isNaN(lat) && !Double.isNaN(lon);
        boolean precise = !Double.isNaN(accuracyM) && accuracyM <= PAIR_MAX_ACCURACY_M;
        boolean speedValid = hasSpeed && speedMps >= 0.0 && speedMps <= MAX_PLAUSIBLE_SPEED_MPS;
        boolean speedAccurate = Double.isNaN(speedAccuracyMps)
                || speedAccuracyMps <= PAIR_MAX_SPEED_ACCURACY_MPS;
        boolean trusted = speedValid && precise && speedAccurate;

        // A drive confirms itself by leaving its origin. Nothing is reported
        // before that, which is what keeps an indoor speed spike silent.
        if (!hasOrigin && hasCoords && precise) {
            originLat = lat;
            originLon = lon;
            hasOrigin = true;
        }
        if (trusted && speedMps >= DRIVE_CONFIRM_MIN_SPEED_MPS) confirmMovingFixes++;
        if (!driveConfirmed && hasOrigin && hasCoords && precise
                && confirmMovingFixes >= DRIVE_CONFIRM_FIXES
                && MotionModeSelector.haversineMeters(originLat, originLon, lat, lon)
                >= DRIVE_CONFIRM_DISTANCE_M) {
            driveConfirmed = true;
        }

        if (hasSpeed && (!hasPrev || timeMs > prevAt)) {
            if (driveConfirmed && hasPrev && trusted && prevTrusted) {
                long dtMs = timeMs - prevAt;
                if (dtMs >= PAIR_MIN_MS && dtMs <= PAIR_MAX_MS) {
                    double avgSpeed = 0.5 * (prevSpeed + speedMps);
                    double expectedM = avgSpeed * (dtMs / 1000.0);
                    double actualM = MotionModeSelector.haversineMeters(
                            prevLat, prevLon, lat, lon);
                    // The ground distance must roughly match the speeds that
                    // were reported. A stationary phone moving 3 m while its
                    // speed says 20 m/s is a glitch, not a stop.
                    boolean displacementPlausible = actualM >= Math.max(0.0, expectedM * 0.35 - 4.0)
                            && actualM <= expectedM * 2.2 + 25.0;
                    if (displacementPlausible) {
                        double rate = (speedMps - prevSpeed) / (dtMs / 1000.0);
                        if (-rate >= HARSH_MPS2 && -rate <= MAX_BRAKE_MPS2
                                && prevSpeed >= BRAKE_FROM_MIN_MPS
                                && timeMs - lastBrakeAt >= HARSH_DEBOUNCE_MS
                                && accelCorroborates(prevAt, timeMs)) {
                            lastBrakeAt = timeMs;
                            out.add(new Event("hard_brake", timeMs, lat, lon, speedMps,
                                    prevSpeed, speedMps, -1L));
                        } else if (rate >= HARSH_MPS2 && rate <= MAX_ACCEL_MPS2
                                && speedMps >= ACCEL_TO_MIN_MPS
                                && timeMs - lastAccelAt >= HARSH_DEBOUNCE_MS
                                && accelCorroborates(prevAt, timeMs)) {
                            lastAccelAt = timeMs;
                            out.add(new Event("rapid_accel", timeMs, lat, lon, speedMps,
                                    prevSpeed, speedMps, -1L));
                        }
                    }
                }
            }
            hasPrev = true;
            prevAt = timeMs;
            prevSpeed = speedMps;
            prevLat = lat;
            prevLon = lon;
            prevTrusted = trusted;
        }

        // A coarse or untrusted fix can neither count toward nor end a
        // confirmed high-speed stretch. Nor can one before the drive is real.
        if (driveConfirmed && trusted) {
            if (speedMps < HIGH_SPEED_REARM_MPS) highReported = false;
            if (speedMps >= HIGH_SPEED_MPS) {
                if (highSince < 0 || timeMs - highLastAt > MAX_GAP_MS) highSince = timeMs;
                highLastAt = timeMs;
                if (!highReported && timeMs - highSince >= HIGH_SPEED_SUSTAIN_MS) {
                    highReported = true;
                    out.add(new Event("high_speed", timeMs, lat, lon, speedMps, Double.NaN,
                            Double.NaN, timeMs - highSince));
                }
            } else {
                highSince = -1L;
            }
        }

        // Phone use: the screen on while moving. A fix with no speed carries an
        // open stretch along but cannot start one, and nothing starts before
        // the drive has proved it is real.
        boolean gap = useSince >= 0 && timeMs - useLastAt > MAX_GAP_MS;
        boolean moving = hasSpeed ? speedMps >= PHONE_USE_MIN_MPS : useSince >= 0;
        if (useSince >= 0 && (gap || !screenInteractive || !moving)) {
            Event e = closeUse();
            if (e != null) out.add(e);
        }
        // Again after a close: a fix with no speed cannot start the next one.
        moving = hasSpeed ? speedMps >= PHONE_USE_MIN_MPS : useSince >= 0;
        if (driveConfirmed && screenInteractive && moving && (useSince < 0 || timeMs >= useLastAt)) {
            if (useSince < 0) {
                useSince = timeMs;
                useLat = lat;
                useLon = lon;
                useTopSpeed = hasSpeed ? speedMps : 0;
            } else if (hasSpeed && speedMps > useTopSpeed) {
                useTopSpeed = speedMps;
            }
            useLastAt = timeMs;
        }
        return out;
    }

    /**
     * One accelerometer sample, in any orientation. The gravity component is
     * estimated with a slow low-pass and subtracted; the remaining horizontal
     * magnitude is smoothed over 200 ms and kept for 4 s so a GPS speed change
     * can be checked against what the phone actually felt.
     */
    void onAccel(long timeMs, double x, double y, double z) {
        if (hasGravity && timeMs < lastAccelSampleAt) return;
        if (!hasGravity || timeMs - lastAccelSampleAt > ACCEL_FRESH_MS) {
            gravityX = x;
            gravityY = y;
            gravityZ = z;
            accelWindow.clear();
            accelHistory.clear();
            hasGravity = true;
        } else {
            gravityX += GRAVITY_ALPHA * (x - gravityX);
            gravityY += GRAVITY_ALPHA * (y - gravityY);
            gravityZ += GRAVITY_ALPHA * (z - gravityZ);
        }

        double linearX = x - gravityX;
        double linearY = y - gravityY;
        double linearZ = z - gravityZ;
        double gravityMag = Math.sqrt(gravityX * gravityX + gravityY * gravityY
                + gravityZ * gravityZ);
        if (gravityMag > 1.0) {
            double vertical = (linearX * gravityX + linearY * gravityY + linearZ * gravityZ)
                    / gravityMag;
            double linearSq = linearX * linearX + linearY * linearY + linearZ * linearZ;
            double horizontal = Math.sqrt(Math.max(0.0, linearSq - vertical * vertical));

            accelWindow.addLast(new double[]{timeMs, horizontal});
            while (!accelWindow.isEmpty()
                    && accelWindow.peekFirst()[0] < timeMs - ACCEL_SMOOTH_WINDOW_MS) {
                accelWindow.removeFirst();
            }
            double sum = 0.0;
            for (double[] sample : accelWindow) sum += sample[1];
            double smooth = accelWindow.isEmpty() ? 0.0 : sum / accelWindow.size();
            accelHistory.addLast(new double[]{timeMs, smooth});
            while (!accelHistory.isEmpty()
                    && accelHistory.peekFirst()[0] < timeMs - ACCEL_KEEP_MS) {
                accelHistory.removeFirst();
            }
        }
        lastAccelSampleAt = timeMs;
    }

    /**
     * Whether the accelerometer felt enough horizontal acceleration around a
     * GPS speed change. With no fresh accelerometer data, GPS alone decides,
     * so a device without the sensor keeps its events.
     */
    boolean accelCorroborates(long fromMs, long toMs) {
        if (!hasGravity || Math.abs(toMs - lastAccelSampleAt) > ACCEL_FRESH_MS) return true;
        for (double[] sample : accelHistory) {
            if (sample[0] >= fromMs - 500L && sample[0] <= toMs + 200L
                    && sample[1] >= ACCEL_CORROBORATE_MPS2) {
                return true;
            }
        }
        return false;
    }

    /**
     * Driving has ended (or the service is stopping): close any open phone use
     * stretch and forget the rest, so the next drive starts clean.
     */
    List<Event> finish() {
        Event e = closeUse();
        hasPrev = false;
        prevTrusted = false;
        hasOrigin = false;
        confirmMovingFixes = 0;
        driveConfirmed = false;
        highSince = -1L;
        highLastAt = -1L;
        highReported = false;
        hasGravity = false;
        lastAccelSampleAt = 0L;
        accelWindow.clear();
        accelHistory.clear();
        return e == null ? Collections.emptyList() : Collections.singletonList(e);
    }

    /** The open stretch as an event when it lasted long enough; either way it ends. */
    private Event closeUse() {
        if (useSince < 0) return null;
        long duration = useLastAt - useSince;
        Event e = duration >= PHONE_USE_MIN_MS
                ? new Event("phone_use", useSince, useLat, useLon, useTopSpeed,
                Double.NaN, Double.NaN, duration)
                : null;
        useSince = -1L;
        useLastAt = -1L;
        return e;
    }
}
