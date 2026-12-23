package com.jarvisos.app;

import java.time.OffsetDateTime;
import java.util.ArrayList;
import java.util.List;
import org.json.JSONArray;
import org.json.JSONObject;

/**
 * The decision rules behind a device's local timer schedule: which sync
 * records to keep, when a timer is due, and what to ring or re-arm when the
 * hub cannot announce it (docs/PUSH.md, the {@code timer_sync} signal from
 * services/execution/handlers/timer.py).
 *
 * <p>Free of Android imports so the rules run in plain JVM tests, like
 * {@link GuardSchedule} and {@link PushNotice}. Storage lives in
 * {@link LocalTimerStore}; arming lives in {@link LocalTimerAlarms}.
 *
 * <p>Scope, stated plainly: the device rings what it was told about. It does
 * not recompute recurring alarms (the server's scheduler owns recurrence and
 * re-announces each firing), and it cannot enforce usage-style state it was
 * never sent - the sync record carries exactly what is needed to ring,
 * snooze and cancel.
 */
final class LocalTimerRules {
    /** Server-sent statuses (the sync record's {@code status} field). */
    static final String STATUS_ACTIVE = "active";
    static final String STATUS_PAUSED = "paused";
    static final String STATUS_CANCELLED = "cancelled";
    /**
     * Local-only statuses, never sent to the server: a timer that expired
     * while the device could not ring ({@link #MISSED_GRACE_MS} long past),
     * and one that has rung (or was announced by the server) and is done.
     */
    static final String STATUS_MISSED = "missed";
    static final String STATUS_FIRED = "fired";

    /**
     * Sync versions at or above this are wall-clock milliseconds, not a
     * Redis counter: the server's version counter falls back to
     * {@code int(now.timestamp() * 1000)} when Redis cannot INCR. A counter
     * that starts over (a restored Redis) reads far below an epoch-ms
     * version, so a scale change back to counter range is accepted as new
     * rather than rejected as stale.
     */
    static final long EPOCH_VERSION_FLOOR = 100_000_000_000L;

    /**
     * A timer whose moment passed at most this long ago still rings when
     * schedules are restored (a reboot or a doze delay must not swallow the
     * ring); older than that it is marked missed instead of startling
     * somebody at 3 a.m. over a pasta timer from yesterday.
     */
    static final long MISSED_GRACE_MS = 5 * 60_000L;

    /** One parsed sync record. Immutable; the store persists the raw JSON. */
    static final class Record {
        final String timerId;
        final String type;
        final String title;
        /** The raw {@code expires_at} text as the server sent it (always UTC). */
        final String expiresAt;
        final long durationSec;
        /** Null when the server sent none; recurrence is opaque to the device. */
        final String recurrence;
        final String sound;
        final String emoji;
        final String targetDevice;
        final List<String> targetDevices;
        final String satellite;
        final String scope;
        final String status;
        final long version;
        /** Rings this phone like its own clock app, whether or not the server can be reached. */
        final boolean ringsPhone;
        final int snoozeMinutes;

        Record(String timerId, String type, String title, String expiresAt, long durationSec,
               String recurrence, String sound, String emoji, String targetDevice,
               List<String> targetDevices, String satellite, String scope, String status,
               long version, boolean ringsPhone, int snoozeMinutes) {
            this.timerId = timerId;
            this.type = type;
            this.title = title;
            this.expiresAt = expiresAt;
            this.durationSec = durationSec;
            this.recurrence = recurrence;
            this.sound = sound;
            this.emoji = emoji;
            this.targetDevice = targetDevice;
            this.targetDevices = targetDevices;
            this.satellite = satellite;
            this.scope = scope;
            this.status = status;
            this.version = version;
            this.ringsPhone = ringsPhone;
            this.snoozeMinutes = snoozeMinutes;
        }

        boolean isAlarm() {
            return "alarm".equals(type);
        }

        /** The due moment in epoch ms, or 0 when {@code expires_at} is unusable. */
        long dueMs() {
            return dueMsFromIso(expiresAt);
        }
    }

    /** What {@link #plan} says to do with the stored records right now. */
    static final class Plan {
        /** (timerId, triggerMs) pairs to arm, soonest first. */
        final List<String> armIds = new ArrayList<>();
        final List<Long> armAtMs = new ArrayList<>();
        /** Timers to mark missed (expired well past the grace window). */
        final List<String> missIds = new ArrayList<>();

        int size() {
            return armIds.size();
        }
    }

    private LocalTimerRules() {}

    /**
     * One sync record as JSON, or null when it cannot be acted on: no
     * {@code timer_id}, an unknown {@code status} (only the server's three
     * arrive over the wire), no {@code version}, or an {@code active} or
     * {@code paused} record whose {@code expires_at} does not parse. A
     * {@code cancelled} record may carry an empty {@code expires_at}.
     */
    static Record parse(String json) {
        return parse(json, false);
    }

    /**
     * A stored record, including this device's own local-only statuses
     * ({@code fired}, {@code missed}), so the store can compare the server's
     * version against what it actually kept.
     */
    static Record parseStored(String json) {
        return parse(json, true);
    }

    private static String text(JSONObject o, String key) {
        return (!o.has(key) || o.isNull(key)) ? "" : o.optString(key, "").trim();
    }

    private static Record parse(String json, boolean allowLocalStatuses) {
        if (json == null || json.trim().isEmpty()) return null;
        JSONObject o;
        try {
            o = new JSONObject(json);
        } catch (Exception e) {
            return null;
        }
        String timerId = text(o, "timer_id");
        if (timerId.isEmpty()) return null;
        if (!o.has("version") || o.isNull("version")) return null;
        long version;
        try {
            version = o.getLong("version");
        } catch (Exception e) {
            return null;
        }
        String status = text(o, "status");
        boolean known = STATUS_ACTIVE.equals(status) || STATUS_PAUSED.equals(status)
                || STATUS_CANCELLED.equals(status);
        boolean localTerminal = allowLocalStatuses
                && (STATUS_MISSED.equals(status) || STATUS_FIRED.equals(status));
        if (!known && !localTerminal) return null;
        String expiresAt = text(o, "expires_at");
        long due = dueMsFromIso(expiresAt);
        if (due <= 0 && !STATUS_CANCELLED.equals(status) && !localTerminal) return null;
        List<String> targets = new ArrayList<>();
        JSONArray arr = o.optJSONArray("target_devices");
        if (arr != null) {
            for (int i = 0; i < arr.length(); i++) {
                if (arr.isNull(i)) continue;
                String d = arr.optString(i, "").trim();
                if (!d.isEmpty()) targets.add(d);
            }
        }
        return new Record(
                timerId,
                orDefault(text(o, "type"), "timer"),
                text(o, "title"),
                expiresAt,
                o.optLong("duration_sec", 0),
                emptyToNull(text(o, "recurrence")),
                emptyToNull(text(o, "sound")),
                emptyToNull(text(o, "emoji")),
                emptyToNull(text(o, "target_device")),
                targets,
                emptyToNull(text(o, "satellite")),
                orDefault(text(o, "scope"), "user"),
                status,
                version,
                o.optBoolean("rings_phone", false),
                o.optInt("snooze_minutes", AlarmRings.DEFAULT_SNOOZE_MINUTES));
    }

    /**
     * Whether a sync record with {@code nextVersion} may overwrite the stored
     * {@code storedVersion}: strictly newer wins; an equal or older one is a
     * replay (and must not undo a local stop, snooze, fired or missed state),
     * except a counter-scale version after an epoch-ms fallback (the server's
     * Redis came back and its counter started over).
     */
    static boolean accepts(long storedVersion, long nextVersion) {
        if (nextVersion > storedVersion) return true;
        return storedVersion >= EPOCH_VERSION_FLOOR && nextVersion < EPOCH_VERSION_FLOOR;
    }

    /** Epoch ms from an ISO-8601 instant ({@code ...Z} or {@code ...+02:00}), 0 on failure. */
    static long dueMsFromIso(String iso) {
        if (iso == null) return 0;
        String s = iso.trim();
        if (s.isEmpty()) return 0;
        try {
            return OffsetDateTime.parse(s).toInstant().toEpochMilli();
        } catch (Exception e) {
            return 0;
        }
    }

    /**
     * Whether the device rings this record when its moment arrives: an
     * {@code active} alarm or phone-targeted timer always does, like the
     * phone's own clock app. Any other timer is announced by the server, and
     * rings here only while the server cannot be reached.
     */
    static boolean ringLocally(Record r, boolean online) {
        return r != null && STATUS_ACTIVE.equals(r.status) && (r.ringsPhone || !online);
    }

    /**
     * What to arm and what to give up on, for the stored records as of
     * {@code nowMs}: an active timer due in the future arms at its moment;
     * one due within the grace window arms immediately (a reboot must not
     * swallow a ring that was seconds away); one due longer than the grace
     * window ago is marked missed. Paused, cancelled, missed and fired
     * records arm nothing.
     *
     * @param recordsJson a JSON object mapping timer id to record JSON
     */
    static Plan plan(String recordsJson, long nowMs) {
        Plan plan = new Plan();
        JSONObject o;
        try {
            o = recordsJson == null || recordsJson.isEmpty() ? new JSONObject() : new JSONObject(recordsJson);
        } catch (Exception e) {
            return plan;
        }
        JSONArray keys = o.names();
        if (keys == null) return plan;
        List<String[]> armed = new ArrayList<>(); // {timerId, triggerMs as string}
        for (int i = 0; i < keys.length(); i++) {
            String id = keys.optString(i);
            Record r = parseStored(o.optString(id));
            if (r == null || !STATUS_ACTIVE.equals(r.status)) continue;
            long due = r.dueMs();
            if (due <= 0) continue;
            if (due > nowMs) {
                armed.add(new String[]{id, Long.toString(due)});
            } else if (nowMs - due <= MISSED_GRACE_MS) {
                // Seconds past its moment (a reboot, a doze delay): ring now.
                armed.add(new String[]{id, Long.toString(nowMs)});
            } else {
                plan.missIds.add(id);
            }
        }
        // Soonest first, so if the OS defers some the ones kept are the earliest.
        armed.sort((a, b) -> Long.compare(Long.parseLong(a[1]), Long.parseLong(b[1])));
        for (String[] a : armed) {
            plan.armIds.add(a[0]);
            plan.armAtMs.add(Long.parseLong(a[1]));
        }
        return plan;
    }

    /** {@code now + minutes} as the ISO-8601 UTC instant the server would send. */
    static String snoozedIso(long nowMs, long minutes) {
        return OffsetDateTime.ofInstant(java.time.Instant.ofEpochMilli(nowMs + minutes * 60_000L),
                java.time.ZoneOffset.UTC).toString();
    }

    private static String emptyToNull(String s) {
        return s == null || s.isEmpty() ? null : s;
    }

    private static String orDefault(String s, String d) {
        return s == null || s.isEmpty() ? d : s;
    }
}