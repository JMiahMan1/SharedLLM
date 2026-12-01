package com.jarvisos.app.widgets;

/**
 * Pure size-tier chooser and time/moon formatting helpers for {@link WeatherWidget}.
 * Shared by Android 12+ responsive {@code RemoteViews} mapping and Android 9-11
 * {@code AppWidgetManager} options-based layout selection.
 */
public final class WeatherWidgetTiers {

    public enum Tier {
        /** 1x1: condition/sun/moon glyph + current temp. */
        TINY_1X1,
        /** 2x1: glyph, current temp, today's high/low. */
        COMPACT_2X1,
        /** 2x2: + condition word, feels like, one planning hint. */
        SQUARE_2X2,
        /** 3x1 / 4x1: current + next 4-5 hours with times and icons. */
        WIDE_3X1,
        /** 4x2: current block + next hours strip + one hint. */
        MEDIUM_4X2,
        /** 4x3+: + 5-day rows, sunrise/sunset, moon phase. */
        LARGE_4X3,
        /** 5x4+: + UV index and wind direction/speed. */
        XLARGE_5X4
    }

    private WeatherWidgetTiers() {}

    /**
     * Choose the widget tier for the given bounding size in dp.
     * Single-row heights (&lt; 105dp) scale horizontally from 1x1 -&gt; 2x1 -&gt; 3x1/4x1.
     * Multi-row heights scale from 2x2 -&gt; 4x2 -&gt; 4x3 -&gt; 5x4+.
     */
    public static Tier chooseTier(float widthDp, float heightDp) {
        if (widthDp <= 0 || heightDp <= 0) {
            return Tier.TINY_1X1;
        }
        if (heightDp < 105f) {
            if (widthDp < 110f) return Tier.TINY_1X1;
            if (widthDp < 185f) return Tier.COMPACT_2X1;
            return Tier.WIDE_3X1;
        }
        if (heightDp < 180f) {
            if (widthDp < 110f) return Tier.TINY_1X1;
            if (widthDp < 220f) return Tier.SQUARE_2X2;
            return Tier.MEDIUM_4X2;
        }
        if (widthDp < 110f) return Tier.TINY_1X1;
        if (widthDp < 220f) return Tier.SQUARE_2X2;
        if (widthDp >= 300f && heightDp >= 260f) return Tier.XLARGE_5X4;
        return Tier.LARGE_4X3;
    }

    /** Representative minimum (widthDp, heightDp) for each tier, for Android 12+ SizeF mapping. */
    public static float[] minSizeDp(Tier tier) {
        switch (tier) {
            case TINY_1X1: return new float[]{48f, 48f};
            case COMPACT_2X1: return new float[]{110f, 48f};
            case WIDE_3X1: return new float[]{185f, 48f};
            case SQUARE_2X2: return new float[]{110f, 110f};
            case MEDIUM_4X2: return new float[]{220f, 110f};
            case LARGE_4X3: return new float[]{220f, 180f};
            case XLARGE_5X4: return new float[]{300f, 260f};
            default: return new float[]{48f, 48f};
        }
    }

    /** Format an hourly strip label ("Now", "2p" in 12h mode, or "14:00" in 24h mode). */
    public static String formatHourLabel(long epochMs, java.util.TimeZone tz, boolean is24Hour, boolean isNow) {
        if (isNow) return "Now";
        java.util.Calendar cal = java.util.Calendar.getInstance(tz, java.util.Locale.US);
        cal.setTimeInMillis(epochMs);
        int hour = cal.get(java.util.Calendar.HOUR_OF_DAY);
        if (is24Hour) {
            return String.format(java.util.Locale.US, "%02d:00", hour);
        }
        int h12 = hour % 12 == 0 ? 12 : hour % 12;
        return h12 + (hour < 12 ? "a" : "p");
    }

    /** Format a clock time ("6:42 AM" in 12h mode, or "06:42" in 24h mode). */
    public static String formatClock(long epochMs, java.util.TimeZone tz, boolean is24Hour) {
        if (epochMs <= 0) return "--";
        java.text.SimpleDateFormat fmt = new java.text.SimpleDateFormat(
                is24Hour ? "HH:mm" : "h:mm a", java.util.Locale.US);
        fmt.setTimeZone(tz);
        return fmt.format(new java.util.Date(epochMs));
    }

    /** Determine daytime vs nighttime from sunrise/sunset window first, falling back to {@code is_day}. */
    public static boolean isDaytime(Boolean isDayFlag, long nowMs, long sunriseMs, long sunsetMs) {
        if (sunriseMs > 0 && sunsetMs > 0 && sunsetMs > sunriseMs) {
            return nowMs >= sunriseMs && nowMs <= sunsetMs;
        }
        return isDayFlag == null || isDayFlag;
    }

    /** Map moon phase name to 0..7 index (0 = New Moon, 4 = Full Moon). */
    public static int moonPhaseIndex(String phase) {
        if (phase == null) return 2;
        String p = phase.trim().toLowerCase(java.util.Locale.ROOT);
        if (p.contains("new")) return 0;
        if (p.contains("waxing crescent")) return 1;
        if (p.contains("first quarter")) return 2;
        if (p.contains("waxing gibbous")) return 3;
        if (p.contains("full")) return 4;
        if (p.contains("waning gibbous")) return 5;
        if (p.contains("last quarter") || p.contains("third quarter")) return 6;
        if (p.contains("waning crescent")) return 7;
        return 2;
    }

    /** Compass label (N, NE, E, SE, S, SW, W, NW) from meteorological wind direction degrees. */
    public static String compassDirection(Double degrees) {
        if (degrees == null || Double.isNaN(degrees) || Double.isInfinite(degrees)) return "";
        String[] dirs = {"N", "NE", "E", "SE", "S", "SW", "W", "NW"};
        double norm = ((degrees % 360.0) + 360.0) % 360.0;
        int idx = (int) Math.round(norm / 45.0) % 8;
        return dirs[idx];
    }

    /** Human-readable cache age when stale or older than 30 minutes; empty string when fresh. */
    public static String cacheAgeLabel(long fetchedAtSeconds, boolean stale, long nowMs) {
        if (fetchedAtSeconds <= 0) return stale ? "Cached" : "";
        long ageSec = Math.max(0L, nowMs / 1000L - fetchedAtSeconds);
        if (!stale && ageSec < 1800L) return "";
        String age;
        if (ageSec < 60L) {
            age = "just now";
        } else if (ageSec < 3600L) {
            age = (ageSec / 60L) + "m ago";
        } else {
            age = (ageSec / 3600L) + "h ago";
        }
        return stale ? "Stale · " + age : "Updated " + age;
    }
}
