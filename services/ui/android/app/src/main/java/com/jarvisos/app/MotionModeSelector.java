package com.jarvisos.app;

/**
 * What the phone is doing (driving, cycling, walking, still), which sets how
 * often {@link LocationTrackingService} asks for a fix and uploads one.
 *
 * One fixed rate cannot serve both ends: a fix every 30 s cut a 1.4 mile drive
 * down to a two-minute trip, while a fix every second on the nightstand would
 * drain the battery for nothing. So Activity Recognition says what the person
 * is doing when Google Play services can tell, and speed says it when it
 * cannot (no permission, no Play services, or Activity Recognition is slow to
 * notice the car): a GPS fix at 7 m/s or more is driving, and three minutes
 * with no fix of 2 m/s or more ends it.
 *
 * A single fast fix is not enough. Indoor GNSS can report a Doppler speed
 * spike while the phone has not moved at all, so a speed-triggered drive
 * needs a second fast fix, real displacement between the two, a plausible
 * implied ground speed, and a trusted speed accuracy. A phone that is sitting
 * still also does not keep a drive alive with jitter: extending the drive
 * needs actual movement.
 *
 * No Android types here, so the rules can be tested without a device.
 */
final class MotionModeSelector {
    /** A fix at this speed or more (about 16 mph) means a vehicle; few people run or walk it. */
    static final double ENTER_DRIVING_MPS = 7.0;
    /** Slower than this (about 4.5 mph) is walking pace or a stop. */
    static final double LEAVE_DRIVING_MPS = 2.0;
    /** Driving ends after this long with no fix at {@link #LEAVE_DRIVING_MPS} or more. */
    static final long LEAVE_DRIVING_AFTER_MS = 3 * 60 * 1000L;
    /** A fix less precise than this is a network or poor GPS fix; its speed is not trusted. */
    static final double SPEED_FIX_MAX_ACCURACY_M = 25.0;
    /** A reported speed accuracy worse than this (about 9 mph) is not trusted. */
    static final double SPEED_FIX_MAX_SPEED_ACCURACY_MPS = 4.0;
    /** 130 mph: faster than any road vehicle this should ever see. */
    static final double MAX_PLAUSIBLE_SPEED_MPS = 58.0;
    /** Two fast fixes this close together confirm a drive. */
    static final long CONFIRM_WINDOW_MS = 45_000L;
    /** The confirming pair must have moved this far (about 98 ft). */
    static final double CONFIRM_MIN_DISTANCE_M = 30.0;
    /** Overriding an explicit STILL needs more evidence: about 262 ft. */
    static final double STILL_CONFIRM_MIN_DISTANCE_M = 80.0;
    /** Implied ground speed across the confirming pair: about 10 mph. */
    static final double CONFIRM_MIN_IMPLIED_MPS = 4.5;
    /** About 134 mph: above this the pair is a GPS teleport, not a drive. */
    static final double CONFIRM_MAX_IMPLIED_MPS = 60.0;
    /** About 2.2 mph: slower than this over 5 s or more is stationary jitter. */
    static final double MOVE_EXTEND_MIN_IMPLIED_MPS = 1.0;

    enum Mode {
        /** A fix every second, any distance, so a drive keeps its shape and its stops. */
        DRIVING("driving", true, 1_000L, 0f, 15_000L),
        CYCLING("cycling", true, 15_000L, 5f, 30_000L),
        /** Walking and running. */
        WALKING("walking", true, 15_000L, 5f, 30_000L),
        /** Wi-Fi and cell positioning once a minute: no GPS for someone sitting still. */
        STILL("still", false, 60_000L, 5f, 30_000L),
        /** Nothing known yet: GPS every 30 s, as before modes, so speed can still find a drive. */
        UNKNOWN("unknown", true, 30_000L, 5f, 30_000L);

        /** Sent with each fix as {@code activity}. */
        final String activity;
        /** GPS-grade fixes (Play services' high accuracy priority) rather than balanced power. */
        final boolean highAccuracy;
        final long intervalMs;
        final float minDistanceM;
        /** At most one upload this often while fixes keep arriving. */
        final long uploadEveryMs;

        Mode(String activity, boolean highAccuracy, long intervalMs, float minDistanceM, long uploadEveryMs) {
            this.activity = activity;
            this.highAccuracy = highAccuracy;
            this.intervalMs = intervalMs;
            this.minDistanceM = minDistanceM;
            this.uploadEveryMs = uploadEveryMs;
        }

        /** The persisted name back to a mode; anything unreadable is {@link #UNKNOWN}. */
        static Mode parse(String name) {
            if (name == null) return UNKNOWN;
            try {
                return Mode.valueOf(name);
            } catch (IllegalArgumentException e) {
                return UNKNOWN;
            }
        }
    }

    private Mode mode;
    /** Fix time of the last trusted fix at walking pace or faster. */
    private long lastMovingAt;
    /** Activity Recognition last said STILL and has not said otherwise since. */
    private boolean activitySaysStill;
    /** The first fast fix of a possible drive, waiting for a moving confirmation. */
    private boolean hasCandidate;
    private long candidateAt;
    private double candidateLat;
    private double candidateLon;
    private boolean candidateHasCoords;
    /** The previous trusted fix with coordinates, for a displacement check. */
    private boolean hasPrevFix;
    private long prevFixAt;
    private double prevFixLat;
    private double prevFixLon;

    MotionModeSelector(Mode mode, long lastMovingAt) {
        this.mode = mode == null ? Mode.UNKNOWN : mode;
        this.lastMovingAt = lastMovingAt;
    }

    Mode mode() {
        return mode;
    }

    long lastMovingAt() {
        return lastMovingAt;
    }

    /** Great-circle distance in metres, for checking that a fast fix actually moved. */
    static double haversineMeters(double lat1, double lon1, double lat2, double lon2) {
        double dLat = Math.toRadians(lat2 - lat1);
        double dLon = Math.toRadians(lon2 - lon1);
        double a = Math.sin(dLat / 2.0) * Math.sin(dLat / 2.0)
                + Math.cos(Math.toRadians(lat1)) * Math.cos(Math.toRadians(lat2))
                * Math.sin(dLon / 2.0) * Math.sin(dLon / 2.0);
        return 6_371_000.0 * 2.0 * Math.atan2(Math.sqrt(a), Math.sqrt(1.0 - a));
    }

    /**
     * An Activity Recognition transition. An enter switches to that mode; an
     * exit of the current one falls back to {@link Mode#UNKNOWN} until the
     * next enter (normally moments later). Returns whether the mode changed.
     */
    boolean onTransition(Mode activity, boolean enter, long nowMs) {
        if (activity == null || activity == Mode.UNKNOWN) return false;
        Mode before = mode;
        if (enter) {
            mode = activity;
            activitySaysStill = activity == Mode.STILL;
            // The three-minute rule counts from here, not from a walk earlier.
            if (activity == Mode.DRIVING && before != Mode.DRIVING) lastMovingAt = nowMs;
            if (before == Mode.DRIVING && activity != Mode.DRIVING) clearDriveTracking();
        } else {
            if (activity == Mode.STILL) activitySaysStill = false;
            if (activity == mode) {
                mode = Mode.UNKNOWN;
                if (before == Mode.DRIVING) clearDriveTracking();
            }
        }
        return mode != before;
    }

    /**
     * A fix without coordinates. Kept for callers and tests that only know
     * speed; it cannot run the displacement checks, so two fast fixes confirm
     * a drive without them.
     */
    boolean onFix(long timeMs, double speedMps, double accuracyM) {
        return onFix(timeMs, speedMps, accuracyM, Double.NaN, Double.NaN, Double.NaN);
    }

    /**
     * A fix. {@code speedMps} is NaN when the fix has no speed (a network
     * fix); such a fix neither starts nor extends a drive. A trust check
     * rejects coarse fixes, impossible speeds and bad speed accuracy, and a
     * drive entry needs two fast fixes with real movement between them.
     * Returns whether the mode changed.
     */
    boolean onFix(long timeMs, double speedMps, double accuracyM, double speedAccuracyMps,
                  double lat, double lon) {
        Mode before = mode;
        boolean hasCoords = !Double.isNaN(lat) && !Double.isNaN(lon);
        boolean trusted = !Double.isNaN(speedMps) && speedMps >= 0.0
                && speedMps <= MAX_PLAUSIBLE_SPEED_MPS
                && !Double.isNaN(accuracyM) && accuracyM <= SPEED_FIX_MAX_ACCURACY_M
                && (Double.isNaN(speedAccuracyMps)
                || speedAccuracyMps <= SPEED_FIX_MAX_SPEED_ACCURACY_MPS);

        // A stationary phone can report a walking-pace speed indoors. Over a
        // longer gap, only real displacement (or a plausible implied speed)
        // keeps a drive alive.
        if (trusted && speedMps >= LEAVE_DRIVING_MPS && timeMs > lastMovingAt) {
            boolean extend = true;
            if (hasCoords && hasPrevFix && timeMs - prevFixAt >= 5_000L) {
                double dist = haversineMeters(prevFixLat, prevFixLon, lat, lon);
                double implied = dist / ((timeMs - prevFixAt) / 1000.0);
                extend = implied >= MOVE_EXTEND_MIN_IMPLIED_MPS || dist >= 15.0;
            }
            if (extend) lastMovingAt = timeMs;
        }

        // Speed can start a drive only after a second fast fix confirms it.
        // Both the pair's displacement and its implied speed must be sane.
        if (trusted && speedMps >= ENTER_DRIVING_MPS
                && mode != Mode.DRIVING && mode != Mode.CYCLING) {
            if (hasCandidate && timeMs > candidateAt
                    && timeMs - candidateAt <= CONFIRM_WINDOW_MS) {
                boolean confirmed = true;
                if (hasCoords && candidateHasCoords) {
                    double dt = (timeMs - candidateAt) / 1000.0;
                    double dist = haversineMeters(candidateLat, candidateLon, lat, lon);
                    double implied = dist / dt;
                    double required = mode == Mode.STILL
                            ? STILL_CONFIRM_MIN_DISTANCE_M : CONFIRM_MIN_DISTANCE_M;
                    confirmed = dist >= required
                            && implied >= CONFIRM_MIN_IMPLIED_MPS
                            && implied <= CONFIRM_MAX_IMPLIED_MPS;
                }
                if (confirmed) {
                    mode = Mode.DRIVING;
                    lastMovingAt = timeMs;
                    hasCandidate = false;
                } else {
                    // A glitch or a teleport: this fix becomes the new start.
                    candidateAt = timeMs;
                    candidateLat = lat;
                    candidateLon = lon;
                    candidateHasCoords = hasCoords;
                }
            } else {
                candidateAt = timeMs;
                candidateLat = lat;
                candidateLon = lon;
                candidateHasCoords = hasCoords;
                hasCandidate = true;
            }
        } else if (trusted && speedMps < LEAVE_DRIVING_MPS) {
            // One spike followed by a stop is not a drive.
            hasCandidate = false;
        }

        if (trusted && hasCoords) {
            prevFixAt = timeMs;
            prevFixLat = lat;
            prevFixLon = lon;
            hasPrevFix = true;
        }

        tick(timeMs);
        return mode != before;
    }

    /**
     * Ends a drive that has been slow (or silent) for three minutes; called
     * with each fix and from the heartbeat, since a parked phone indoors may
     * send no fix at all. A phone Activity Recognition still calls STILL goes
     * back to {@link Mode#STILL}, not to the 30 s high-accuracy UNKNOWN loop
     * that would keep waking GNSS all night. Returns whether the mode changed.
     */
    boolean tick(long nowMs) {
        if (mode == Mode.DRIVING && nowMs - lastMovingAt >= LEAVE_DRIVING_AFTER_MS) {
            mode = activitySaysStill ? Mode.STILL : Mode.UNKNOWN;
            clearDriveTracking();
            return true;
        }
        return false;
    }

    /**
     * Activity Recognition is no longer delivering (permission taken back, Play
     * services gone). Still, walking and cycling only ever came from it, and
     * still in particular asks for no GPS, so speed could never end it: fall
     * back to {@link Mode#UNKNOWN}. Returns whether the mode changed.
     */
    boolean dropActivityRecognition() {
        activitySaysStill = false;
        if (mode == Mode.STILL || mode == Mode.WALKING || mode == Mode.CYCLING) {
            mode = Mode.UNKNOWN;
            clearDriveTracking();
            return true;
        }
        return false;
    }

    /** Forget the pending drive candidate and the previous displacement fix. */
    private void clearDriveTracking() {
        hasCandidate = false;
        hasPrevFix = false;
    }
}
