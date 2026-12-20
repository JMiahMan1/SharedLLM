package com.jarvisos.app.widgets;

import java.text.SimpleDateFormat;
import java.util.Calendar;
import java.util.Date;
import java.util.Locale;
import java.util.TimeZone;

/**
 * Times as the widgets show them. The server sends ISO-8601: with an offset
 * or "Z" (an instant), without one (household local time, which is the
 * phone's zone at home), or a bare date (an all-day event). Pure.
 */
public final class WidgetTime {

    private WidgetTime() {}

    /** Epoch millis for an ISO date or date-time, or 0 when it cannot be read. */
    public static long parse(String iso, TimeZone local) {
        if (iso == null) return 0;
        String s = iso.trim();
        if (s.isEmpty() || "null".equals(s)) return 0;
        try {
            if (s.length() == 10) {
                SimpleDateFormat f = new SimpleDateFormat("yyyy-MM-dd", Locale.US);
                f.setTimeZone(local);
                Date d = f.parse(s);
                return d == null ? 0 : d.getTime();
            }
            String base = s.length() >= 19 ? s.substring(0, 19).replace(' ', 'T') : s;
            String rest = s.length() > 19 ? s.substring(19) : "";
            // Drop fractional seconds, keep the zone.
            if (rest.startsWith(".")) {
                int i = 1;
                while (i < rest.length() && Character.isDigit(rest.charAt(i))) i++;
                rest = rest.substring(i);
            }
            SimpleDateFormat f = new SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ss", Locale.US);
            if (rest.isEmpty()) {
                f.setTimeZone(local);
            } else if (rest.equals("Z")) {
                f.setTimeZone(TimeZone.getTimeZone("UTC"));
            } else {
                f.setTimeZone(TimeZone.getTimeZone("GMT" + rest));
            }
            Date d = f.parse(base);
            return d == null ? 0 : d.getTime();
        } catch (Exception e) {
            return 0;
        }
    }

    public static long parse(String iso) {
        return parse(iso, TimeZone.getDefault());
    }

    /** "9:15 PM". */
    public static String clock(long ms, TimeZone tz) {
        SimpleDateFormat f = new SimpleDateFormat("h:mm a", Locale.US);
        f.setTimeZone(tz);
        return f.format(new Date(ms));
    }

    public static String clock(long ms) {
        return clock(ms, TimeZone.getDefault());
    }

    /** "Today", "Tomorrow", or the weekday ("Tue") for later this week, else "Nov 12". */
    public static String day(long ms, long now, TimeZone tz) {
        Calendar a = Calendar.getInstance(tz, Locale.US);
        a.setTimeInMillis(now);
        Calendar b = Calendar.getInstance(tz, Locale.US);
        b.setTimeInMillis(ms);
        int diff = dayIndex(b) - dayIndex(a);
        if (diff == 0) return "Today";
        if (diff == 1) return "Tomorrow";
        if (diff == -1) return "Yesterday";
        SimpleDateFormat f = new SimpleDateFormat(diff > 1 && diff < 7 ? "EEE" : "MMM d", Locale.US);
        f.setTimeZone(tz);
        return f.format(new Date(ms));
    }

    private static int dayIndex(Calendar c) {
        return c.get(Calendar.YEAR) * 400 + c.get(Calendar.DAY_OF_YEAR);
    }

    /** "1h 20m", "45m", "0m". */
    public static String minutes(int min) {
        if (min < 0) min = 0;
        if (min < 60) return min + "m";
        int h = min / 60;
        int m = min % 60;
        return m == 0 ? h + "h" : h + "h " + m + "m";
    }

    /** Human label for a recurrence rule; null when not repeating. */
    public static String recurrenceLabel(String recurrence) {
        if (recurrence == null) return null;
        String raw = recurrence.trim();
        if (raw.isEmpty()) return null;
        String lc = raw.toLowerCase(Locale.US);
        java.util.regex.Matcher every = java.util.regex.Pattern
                .compile("every\\s+(\\d+)\\s*(minute|min|hour|hr|day|week)s?")
                .matcher(lc);
        if (every.find()) {
            int n = Math.max(1, Integer.parseInt(every.group(1)));
            String unit = every.group(2);
            String name;
            if ("minute".equals(unit) || "min".equals(unit)) name = "minute";
            else if ("hour".equals(unit) || "hr".equals(unit)) name = "hour";
            else if ("week".equals(unit)) name = "week";
            else name = "day";
            return "Every " + n + " " + name + (n == 1 ? "" : "s");
        }
        if (lc.contains("weekday")) return "Weekdays";
        if (lc.contains("weekend")) return "Weekends";
        if (lc.contains("biweek") || lc.contains("bi-week")) return "Every 2 weeks";
        if (lc.contains("yearly") || lc.contains("annual")) return "Yearly";
        if (lc.contains("monthly") || lc.contains("month")) return "Monthly";
        if (lc.contains("weekly") || lc.contains("week")) return "Weekly";
        if (lc.contains("hourly") || lc.matches(".*\\bhour\\b.*")) return "Hourly";
        if (lc.contains("daily") || lc.contains("day")) return "Daily";
        // Unknown but present: show the raw rule rather than hiding cadence.
        return raw.substring(0, 1).toUpperCase(Locale.US) + raw.substring(1);
    }

    /**
     * Next future occurrence for a repeating alarm, in the local timezone.
     * Calendar rules preserve wall-clock time (DST-safe). Interval rules use
     * fixed durations. Returns 0 when not repeating/invalid.
     */
    public static long nextOccurrence(long anchorMs, String recurrence, long nowMs, TimeZone tz) {
        if (anchorMs <= 0 || recurrence == null || recurrence.trim().isEmpty()) return 0;
        if (anchorMs > nowMs) return anchorMs;
        String lc = recurrence.trim().toLowerCase(Locale.US);
        java.util.regex.Matcher every = java.util.regex.Pattern
                .compile("every\\s+(\\d+)\\s*(minute|min|hour|hr|day|week)s?")
                .matcher(lc);
        if (every.find()) {
            int n = Math.max(1, Integer.parseInt(every.group(1)));
            String unit = every.group(2);
            long stepMs;
            if ("minute".equals(unit) || "min".equals(unit)) stepMs = n * 60_000L;
            else if ("hour".equals(unit) || "hr".equals(unit)) stepMs = n * 3_600_000L;
            else if ("week".equals(unit)) stepMs = n * 7L * 86_400_000L;
            else stepMs = n * 86_400_000L;
            long steps = ((nowMs - anchorMs) / stepMs) + 1;
            long next = anchorMs + steps * stepMs;
            while (next <= nowMs) next += stepMs;
            return next;
        }

        Calendar c = Calendar.getInstance(tz, Locale.US);
        c.setTimeInMillis(anchorMs);
        // Preserve wall-clock fields.
        for (int i = 0; i < 4000 && c.getTimeInMillis() <= nowMs; i++) {
            if (lc.contains("weekday")) {
                do { c.add(Calendar.DAY_OF_YEAR, 1); }
                while (isWeekendDay(c));
            } else if (lc.contains("weekend")) {
                do { c.add(Calendar.DAY_OF_YEAR, 1); }
                while (!isWeekendDay(c));
            } else if (lc.contains("biweek") || lc.contains("bi-week")) {
                c.add(Calendar.DAY_OF_YEAR, 14);
            } else if (lc.contains("yearly") || lc.contains("annual")) {
                addYearsKeepingDay(c, 1);
            } else if (lc.contains("monthly") || lc.contains("month")) {
                addMonthsKeepingDay(c, 1);
            } else if (lc.contains("weekly") || lc.contains("week")) {
                c.add(Calendar.DAY_OF_YEAR, 7);
            } else if (lc.contains("hourly") || lc.matches(".*\\bhour\\b.*")) {
                c.add(Calendar.HOUR_OF_DAY, 1);
            } else {
                // daily / unknown-but-repeating: calendar day to preserve wall clock.
                c.add(Calendar.DAY_OF_YEAR, 1);
            }
        }
        return c.getTimeInMillis() > nowMs ? c.getTimeInMillis() : 0;
    }

    private static boolean isWeekendDay(Calendar c) {
        int d = c.get(Calendar.DAY_OF_WEEK);
        return d == Calendar.SATURDAY || d == Calendar.SUNDAY;
    }

    private static void addMonthsKeepingDay(Calendar c, int months) {
        int day = c.get(Calendar.DAY_OF_MONTH);
        int hour = c.get(Calendar.HOUR_OF_DAY);
        int minute = c.get(Calendar.MINUTE);
        int second = c.get(Calendar.SECOND);
        int ms = c.get(Calendar.MILLISECOND);
        c.set(Calendar.DAY_OF_MONTH, 1);
        c.add(Calendar.MONTH, months);
        int last = c.getActualMaximum(Calendar.DAY_OF_MONTH);
        c.set(Calendar.DAY_OF_MONTH, Math.min(day, last));
        c.set(Calendar.HOUR_OF_DAY, hour);
        c.set(Calendar.MINUTE, minute);
        c.set(Calendar.SECOND, second);
        c.set(Calendar.MILLISECOND, ms);
    }

    private static void addYearsKeepingDay(Calendar c, int years) {
        int month = c.get(Calendar.MONTH);
        int day = c.get(Calendar.DAY_OF_MONTH);
        c.add(Calendar.YEAR, years);
        if (c.get(Calendar.MONTH) != month) {
            c.set(Calendar.DAY_OF_MONTH, 0); // clamp Feb 29 -> Feb 28
        } else {
            int last = c.getActualMaximum(Calendar.DAY_OF_MONTH);
            c.set(Calendar.DAY_OF_MONTH, Math.min(day, last));
        }
    }
}
