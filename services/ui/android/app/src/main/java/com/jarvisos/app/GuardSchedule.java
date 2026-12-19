package com.jarvisos.app;

import org.json.JSONArray;
import org.json.JSONObject;

import java.time.DayOfWeek;
import java.time.Instant;
import java.time.LocalDate;
import java.time.LocalDateTime;
import java.time.LocalTime;
import java.time.ZoneId;
import java.time.ZoneOffset;
import java.time.ZonedDateTime;
import java.util.EnumSet;
import java.util.List;

/**
 * The offline schedule evaluator: whether the phone should be locked right
 * now, from a cached snapshot of the member's own rules: the gateway's
 * {@code offline_schedule} field (services/common/guard_schedule.py) and
 * the device's own clock - no server needed.
 *
 * <p>Pure Java on purpose (like {@link GuardRules} and {@link LockWarning}):
 * the decision is tested on the JVM, and the guard service only wires the
 * answer into enforcement. The windows follow the server's semantics exactly
 * ({@code services/common/screen_time.py}): a window counts its start and
 * not its end, in the snapshot's time zone; a start after the end runs overnight
 * (21:00-06:30), and a start equal to the end is not a window. Bedtime is
 * checked before school, the order the server evaluates them in.
 *
 * <p>What this deliberately does NOT decide: usage-limit locks ("you have X
 * minutes left"). Counting usage needs the server (or local usage tracking,
 * which does not exist yet), so a stale phone enforces the scheduled windows
 * only - bedtime and school hours - and says nothing about minutes. That is
 * documented rather than guessed at (docs/MDM.md).
 *
 * <p>Time zones: the windows belong to the household, so they are evaluated
 * in the snapshot's zone whatever zone the phone itself is in (a phone that
 * travels keeps its home schedule). An unknown or missing snapshot zone falls
 * back to the device's zone. {@code clockOffsetMs} corrects a device clock
 * known to be skewed (a trusted time reference arrived over the family BLE
 * path, docs/FAMILY_HUB.md); the caller bounds it. It never sets the system
 * clock.
 */
final class GuardSchedule {

    /** The snapshot shape this device understands; anything else is ignored. */
    static final String VERSION = "jarvis-guard-schedule-v1";

    private GuardSchedule() {}

    /** One lock window in minutes from midnight; {@code startMin > endMin} runs overnight. */
    static final class Window {
        final int startMin;
        final int endMin;

        Window(int startMin, int endMin) {
            this.startMin = startMin;
            this.endMin = endMin;
        }

        boolean covers(int minutesOfDay) {
            if (startMin < endMin) return minutesOfDay >= startMin && minutesOfDay < endMin;
            return minutesOfDay >= startMin || minutesOfDay < endMin; // overnight
        }

        /** When the occurrence of this window containing {@code at} ends, or null when outside it. */
        ZonedDateTime endOf(ZonedDateTime at) {
            int minutes = at.getHour() * 60 + at.getMinute();
            if (!covers(minutes)) return null;
            LocalDate day = at.toLocalDate();
            // Overnight window past its start: the end falls on the next day.
            if (startMin >= endMin && minutes >= startMin) day = day.plusDays(1);
            // On a fall-back overlap the local end time occurs twice; choosing
            // the later occurrence keeps the window covering the whole repeated
            // hour instead of ending in the past during its second pass.
            return localLatest(day, LocalTime.of(endMin / 60, endMin % 60), at.getZone());
        }

        /** The next start of this window strictly after {@code at}. */
        ZonedDateTime nextStart(ZonedDateTime at) {
            LocalTime time = LocalTime.of(startMin / 60, startMin % 60);
            LocalDate today = at.toLocalDate();
            for (int offset = 0; offset <= 2; offset++) {
                ZonedDateTime candidate = firstAfter(at, today.plusDays(offset), time);
                if (candidate != null) return candidate;
            }
            return localLatest(today.plusDays(1), time, at.getZone());
        }
    }

    /**
     * The latest occurrence of a local date/time in {@code zone}: on a
     * fall-back overlap this is the later offset; on a spring-forward gap the
     * zone shifts it forward to the first valid instant, as atZone does.
     */
    private static ZonedDateTime localLatest(LocalDate day, LocalTime time, ZoneId zone) {
        LocalDateTime ldt = LocalDateTime.of(day, time);
        List<ZoneOffset> offsets = zone.getRules().getValidOffsets(ldt);
        if (offsets.isEmpty()) return ldt.atZone(zone);
        ZonedDateTime best = null;
        for (ZoneOffset offset : offsets) {
            ZonedDateTime candidate = ZonedDateTime.ofLocal(ldt, zone, offset);
            if (best == null || candidate.toInstant().isAfter(best.toInstant())) best = candidate;
        }
        return best;
    }

    /**
     * The earliest occurrence of a local date/time strictly after {@code at}.
     * A fall-back repeated time returns its second occurrence when the first
     * is not after {@code at}, so a next-start is never skipped.
     */
    private static ZonedDateTime firstAfter(ZonedDateTime at, LocalDate day, LocalTime time) {
        ZoneId zone = at.getZone();
        LocalDateTime ldt = LocalDateTime.of(day, time);
        List<ZoneOffset> offsets = zone.getRules().getValidOffsets(ldt);
        ZonedDateTime best = null;
        if (offsets.isEmpty()) {
            ZonedDateTime candidate = ldt.atZone(zone);
            if (candidate.toInstant().isAfter(at.toInstant())) best = candidate;
        } else {
            for (ZoneOffset offset : offsets) {
                ZonedDateTime candidate = ZonedDateTime.ofLocal(ldt, zone, offset);
                if (candidate.toInstant().isAfter(at.toInstant())
                        && (best == null || candidate.toInstant().isBefore(best.toInstant()))) {
                    best = candidate;
                }
            }
        }
        return best;
    }

    /** A parsed offline schedule snapshot: the windows a device can enforce with no server. */
    static final class Snapshot {
        final String snapshotId;
        final String syncedAt;
        final String serverTime;
        final String zoneName;
        final ZoneId zone; // null when the name is unusable; the caller falls back to the device zone
        final Window bedtime; // null when the member has none
        final Window school; // null when the member has none
        final EnumSet<DayOfWeek> schoolDays;

        Snapshot(String snapshotId, String syncedAt, String serverTime, String zoneName, ZoneId zone,
                 Window bedtime, Window school, EnumSet<DayOfWeek> schoolDays) {
            this.snapshotId = snapshotId;
            this.syncedAt = syncedAt;
            this.serverTime = serverTime;
            this.zoneName = zoneName;
            this.zone = zone;
            this.bedtime = bedtime;
            this.school = school;
            this.schoolDays = schoolDays;
        }
    }

    /** The evaluated state at one instant: what to enforce, and when to look again. */
    static final class State {
        final boolean locked;
        /** "bedtime", "school", or "" when the schedule locks nothing. */
        final String reason;
        /** Epoch ms the current window ends (0 when not locked). */
        final long windowEndMs;
        /** Epoch ms of the next schedule change in either direction (0 when none within the week). */
        final long nextChangeMs;
        /** "bedtime"/"school" for {@link #nextChangeMs}, "" when there is none. */
        final String nextReason;

        State(boolean locked, String reason, long windowEndMs, long nextChangeMs, String nextReason) {
            this.locked = locked;
            this.reason = reason;
            this.windowEndMs = windowEndMs;
            this.nextChangeMs = nextChangeMs;
            this.nextReason = nextReason;
        }
    }

    /** "21:30" -> minutes from midnight; anything else (or out of range) -> null. */
    static Integer hhmmToMin(String value) {
        if (value == null) return null;
        String[] parts = value.trim().split(":", -1);
        if (parts.length != 2) return null;
        try {
            int h = Integer.parseInt(parts[0]);
            int m = Integer.parseInt(parts[1]);
            if (h < 0 || h > 23 || m < 0 || m > 59) return null;
            return h * 60 + m;
        } catch (NumberFormatException e) {
            return null;
        }
    }

    private static Window window(JSONObject o) {
        if (o == null) return null;
        Integer s = hhmmToMin(o.optString("start", ""));
        Integer e = hhmmToMin(o.optString("end", ""));
        if (s == null || e == null || s.intValue() == e.intValue()) return null; // not a window (the server never sends start == end)
        return new Window(s, e);
    }

    private static EnumSet<DayOfWeek> days(JSONArray array) {
        EnumSet<DayOfWeek> out = EnumSet.noneOf(DayOfWeek.class);
        if (array != null) {
            for (int i = 0; i < array.length(); i++) {
                DayOfWeek d = dayOfWeek(array.optString(i, ""));
                if (d != null) out.add(d);
            }
        }
        return out;
    }

    private static DayOfWeek dayOfWeek(String name) {
        switch (name) {
            case "mon": return DayOfWeek.MONDAY;
            case "tue": return DayOfWeek.TUESDAY;
            case "wed": return DayOfWeek.WEDNESDAY;
            case "thu": return DayOfWeek.THURSDAY;
            case "fri": return DayOfWeek.FRIDAY;
            case "sat": return DayOfWeek.SATURDAY;
            case "sun": return DayOfWeek.SUNDAY;
            default: return null;
        }
    }

    /**
     * The snapshot in a status answer, or null: malformed JSON, an unknown
     * version, or no windows at all. A device keeps the last good snapshot
     * when an answer carries none (an older hub), exactly like the offline
     * codes.
     */
    static Snapshot parse(String json) {
        if (json == null || json.isEmpty()) return null;
        try {
            JSONObject o = new JSONObject(json);
            if (!VERSION.equals(o.optString("version", ""))) return null;
            String zoneName = o.optString("timezone", "").trim();
            ZoneId zone = null;
            if (!zoneName.isEmpty()) {
                try {
                    zone = ZoneId.of(zoneName);
                } catch (RuntimeException e) {
                    zone = null; // unusable name: evaluate in the device's zone instead
                }
            }
            Window bedtime = window(o.optJSONObject("bedtime"));
            JSONObject schoolJson = o.optJSONObject("school");
            Window school = window(schoolJson);
            if (school == null) return bedtime == null ? null : new Snapshot(
                    o.optString("snapshot_id", ""), o.optString("synced_at", ""), o.optString("server_time", ""),
                    zoneName, zone, bedtime, null, EnumSet.noneOf(DayOfWeek.class));
            EnumSet<DayOfWeek> schoolDays = days(schoolJson.optJSONArray("days"));
            if (schoolDays.isEmpty()) {
                // The server defaults to weekdays; a snapshot that names no days means the same.
                schoolDays = EnumSet.of(DayOfWeek.MONDAY, DayOfWeek.TUESDAY, DayOfWeek.WEDNESDAY,
                        DayOfWeek.THURSDAY, DayOfWeek.FRIDAY);
            }
            return new Snapshot(o.optString("snapshot_id", ""), o.optString("synced_at", ""),
                    o.optString("server_time", ""), zoneName, zone, bedtime, school, schoolDays);
        } catch (Exception e) { // JSONException on malformed input; anything unusable means no snapshot
            return null;
        }
    }

    /** Evaluate at the device's clock, no correction, device zone as the fallback. */
    static State evaluate(Snapshot snap, long epochMs) {
        return evaluate(snap, epochMs, 0L, ZoneId.systemDefault());
    }

    /**
     * Whether the schedule locks the phone at {@code epochMs + clockOffsetMs},
     * and when the next change comes. {@code clockOffsetMs} is the bounded
     * correction from a trusted time reference (0 when the clock is trusted);
     * {@code deviceZone} is used only when the snapshot names no usable zone.
     */
    static State evaluate(Snapshot snap, long epochMs, long clockOffsetMs, ZoneId deviceZone) {
        if (snap == null) return new State(false, "", 0L, 0L, "");
        ZoneId zone = snap.zone != null ? snap.zone : deviceZone;
        ZonedDateTime now = Instant.ofEpochMilli(epochMs + clockOffsetMs).atZone(zone);
        int minutes = now.getHour() * 60 + now.getMinute();

        // Bedtime first, the order the server evaluates in; then school on its
        // start day (an overnight window before its end belongs to yesterday's
        // school day).
        ZonedDateTime end = snap.bedtime != null ? snap.bedtime.endOf(now) : null;
        String reason = end != null ? "bedtime" : "";
        if (end == null && snap.school != null && schoolApplies(snap, now, minutes)) {
            end = snap.school.endOf(now);
            if (end != null) reason = "school";
        }

        // While locked, the next change is this window's end (a start inside
        // the locked window is a no-op). While unlocked, it is the earliest
        // upcoming window start.
        long nextChangeMs = 0L;
        String nextReason = "";
        if (end != null) {
            nextChangeMs = end.toInstant().toEpochMilli();
            nextReason = reason;
        } else {
            if (snap.bedtime != null) {
                ZonedDateTime start = snap.bedtime.nextStart(now);
                nextChangeMs = start.toInstant().toEpochMilli();
                nextReason = "bedtime";
            }
            if (snap.school != null) {
                ZonedDateTime start = nextSchoolStart(snap, now);
                if (start != null && (nextChangeMs == 0L
                        || start.toInstant().toEpochMilli() < nextChangeMs)) {
                    nextChangeMs = start.toInstant().toEpochMilli();
                    nextReason = "school";
                }
            }
        }
        return new State(end != null, reason, end != null ? end.toInstant().toEpochMilli() : 0L,
                nextChangeMs, nextReason);
    }

    /** Whether the school window covers now on its start day's school days. */
    private static boolean schoolApplies(Snapshot snap, ZonedDateTime now, int minutes) {
        if (!snap.school.covers(minutes)) return false;
        LocalDate startDay = now.toLocalDate();
        if (snap.school.startMin > snap.school.endMin && minutes < snap.school.endMin) {
            startDay = startDay.minusDays(1);
        }
        return snap.schoolDays.contains(startDay.getDayOfWeek());
    }

    /** The next school-window start on one of the school days, strictly after {@code at}. */
    private static ZonedDateTime nextSchoolStart(Snapshot snap, ZonedDateTime at) {
        LocalTime time = LocalTime.of(snap.school.startMin / 60, snap.school.startMin % 60);
        LocalDate today = at.toLocalDate();
        for (int offset = 0; offset <= 7; offset++) {
            LocalDate date = today.plusDays(offset);
            if (!snap.schoolDays.contains(date.getDayOfWeek())) continue;
            ZonedDateTime candidate = firstAfter(at, date, time);
            if (candidate != null) return candidate;
        }
        return null;
    }
}