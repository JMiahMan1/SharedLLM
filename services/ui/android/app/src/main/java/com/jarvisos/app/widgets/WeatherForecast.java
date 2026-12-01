package com.jarvisos.app.widgets;

import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.SimpleTimeZone;
import java.util.TimeZone;
import org.json.JSONArray;
import org.json.JSONObject;

/**
 * Pure parser for the extended {@code /api/weather} JSON payload.
 * Handles missing optional fields gracefully so older or partial payloads
 * never crash the widget.
 */
public final class WeatherForecast {

    public static final class Current {
        public final Double temp;
        public final Double feelsLike;
        public final Double humidity;
        public final Double wind;
        public final Double windDir;
        public final Double uv;
        public final Double cloud;
        public final Double visibility;
        public final Double precip;
        public final Integer code;
        public final String label;
        public final String icon;
        public final Boolean isDay;
        public final long tsMs;
        public final String moonPhase;
        public final Double moonIllumination;

        Current(Double temp, Double feelsLike, Double humidity, Double wind, Double windDir,
                Double uv, Double cloud, Double visibility, Double precip, Integer code,
                String label, String icon, Boolean isDay, long tsMs,
                String moonPhase, Double moonIllumination) {
            this.temp = temp;
            this.feelsLike = feelsLike;
            this.humidity = humidity;
            this.wind = wind;
            this.windDir = windDir;
            this.uv = uv;
            this.cloud = cloud;
            this.visibility = visibility;
            this.precip = precip;
            this.code = code;
            this.label = label;
            this.icon = icon;
            this.isDay = isDay;
            this.tsMs = tsMs;
            this.moonPhase = moonPhase;
            this.moonIllumination = moonIllumination;
        }
    }

    public static final class HourPoint {
        public final String timeIso;
        public final long tsMs;
        public final Double temp;
        public final Double precipProb;
        public final Double precip;
        public final String icon;
        public final Boolean isDay;

        HourPoint(String timeIso, long tsMs, Double temp, Double precipProb, Double precip,
                  String icon, Boolean isDay) {
            this.timeIso = timeIso;
            this.tsMs = tsMs;
            this.temp = temp;
            this.precipProb = precipProb;
            this.precip = precip;
            this.icon = icon;
            this.isDay = isDay;
        }
    }

    public static final class DayPoint {
        public final String date;
        public final long tsMs;
        public final Double high;
        public final Double low;
        public final Double precipProb;
        public final String icon;
        public final String label;
        public final String sunriseIso;
        public final String sunsetIso;
        public final long sunriseMs;
        public final long sunsetMs;
        public final Double cloud;
        public final String moonPhase;
        public final Double moonIllumination;
        public final Double uvMax;
        public final Double windDirDominant;
        public final List<String> hints;

        DayPoint(String date, long tsMs, Double high, Double low, Double precipProb,
                 String icon, String label, String sunriseIso, String sunsetIso,
                 long sunriseMs, long sunsetMs, Double cloud, String moonPhase,
                 Double moonIllumination, Double uvMax, Double windDirDominant, List<String> hints) {
            this.date = date;
            this.tsMs = tsMs;
            this.high = high;
            this.low = low;
            this.precipProb = precipProb;
            this.icon = icon;
            this.label = label;
            this.sunriseIso = sunriseIso;
            this.sunsetIso = sunsetIso;
            this.sunriseMs = sunriseMs;
            this.sunsetMs = sunsetMs;
            this.cloud = cloud;
            this.moonPhase = moonPhase;
            this.moonIllumination = moonIllumination;
            this.uvMax = uvMax;
            this.windDirDominant = windDirDominant;
            this.hints = hints;
        }
    }

    public final String locationName;
    public final int utcOffsetSeconds;
    public final TimeZone forecastTimeZone;
    public final String unitSystem;
    public final String tempUnit;
    public final String windUnit;
    public final long fetchedAtSeconds;
    public final boolean stale;
    public final Current current;
    public final List<HourPoint> hourly;
    public final List<DayPoint> daily;
    public final List<String> hints;

    private WeatherForecast(String locationName, int utcOffsetSeconds, TimeZone forecastTimeZone,
                            String unitSystem, String tempUnit, String windUnit,
                            long fetchedAtSeconds, boolean stale, Current current,
                            List<HourPoint> hourly, List<DayPoint> daily, List<String> hints) {
        this.locationName = locationName;
        this.utcOffsetSeconds = utcOffsetSeconds;
        this.forecastTimeZone = forecastTimeZone;
        this.unitSystem = unitSystem;
        this.tempUnit = tempUnit;
        this.windUnit = windUnit;
        this.fetchedAtSeconds = fetchedAtSeconds;
        this.stale = stale;
        this.current = current;
        this.hourly = hourly;
        this.daily = daily;
        this.hints = hints;
    }

    public static WeatherForecast parse(JSONObject root) {
        if (root == null) return null;
        JSONObject loc = root.optJSONObject("location");
        String locationName = optText(loc, "name");
        if (locationName.isEmpty()) locationName = "Weather";

        int offsetSec = root.optInt("utc_offset_seconds", 0);
        TimeZone tz = new SimpleTimeZone(offsetSec * 1000, "ForecastTZ");

        JSONObject units = root.optJSONObject("units");
        String unitSystem = optText(units, "system");
        if (unitSystem.isEmpty()) unitSystem = "imperial";
        String tempUnit = optText(units, "temp");
        if (tempUnit.isEmpty()) tempUnit = "metric".equals(unitSystem) ? "°C" : "°F";
        String windUnit = optText(units, "wind");
        if (windUnit.isEmpty()) windUnit = "metric".equals(unitSystem) ? "km/h" : "mph";

        long fetchedAt = root.isNull("fetched_at") ? 0L : Math.round(root.optDouble("fetched_at", 0.0));
        boolean stale = root.optBoolean("stale", false);

        JSONObject curObj = root.optJSONObject("current");
        Current cur = parseCurrent(curObj);

        List<HourPoint> hourly = new ArrayList<>();
        JSONArray hourlyArr = root.optJSONArray("hourly");
        if (hourlyArr != null) {
            for (int i = 0; i < hourlyArr.length(); i++) {
                JSONObject h = hourlyArr.optJSONObject(i);
                if (h == null) continue;
                String timeIso = optText(h, "time");
                long tsMs = h.isNull("ts") ? parseIso(timeIso, tz) : Math.round(h.optDouble("ts", 0.0) * 1000.0);
                Boolean isDay = null;
                if (!h.isNull("is_day")) {
                    Object rawDay = h.opt("is_day");
                    if (rawDay instanceof Boolean) isDay = (Boolean) rawDay;
                    else if (rawDay instanceof Number) isDay = ((Number) rawDay).intValue() != 0;
                }
                hourly.add(new HourPoint(
                        timeIso,
                        tsMs,
                        optDouble(h, "temp"),
                        optDouble(h, "precip_prob"),
                        optDouble(h, "precip"),
                        optText(h, "icon"),
                        isDay
                ));
            }
        }

        List<DayPoint> daily = new ArrayList<>();
        JSONArray dailyArr = root.optJSONArray("daily");
        if (dailyArr != null) {
            for (int i = 0; i < dailyArr.length(); i++) {
                JSONObject d = dailyArr.optJSONObject(i);
                if (d == null) continue;
                String date = optText(d, "date");
                long tsMs = d.isNull("ts") ? parseIso(date, tz) : Math.round(d.optDouble("ts", 0.0) * 1000.0);
                String sunriseIso = optText(d, "sunrise");
                String sunsetIso = optText(d, "sunset");
                long sunriseMs = parseIso(sunriseIso, tz);
                long sunsetMs = parseIso(sunsetIso, tz);
                daily.add(new DayPoint(
                        date,
                        tsMs,
                        optDouble(d, "high"),
                        optDouble(d, "low"),
                        optDouble(d, "precip_prob"),
                        optText(d, "icon"),
                        optText(d, "label"),
                        sunriseIso,
                        sunsetIso,
                        sunriseMs,
                        sunsetMs,
                        optDouble(d, "cloud"),
                        optText(d, "moon_phase"),
                        optDouble(d, "moon_illumination"),
                        optDouble(d, "uv_max"),
                        optDouble(d, "wind_dir_dominant"),
                        parseStringList(d.optJSONArray("hints"))
                ));
            }
        }

        List<String> hints = parseStringList(root.optJSONArray("hints"));
        if (hints.isEmpty() && !daily.isEmpty()) {
            hints = daily.get(0).hints;
        }

        return new WeatherForecast(
                locationName,
                offsetSec,
                tz,
                unitSystem,
                tempUnit,
                windUnit,
                fetchedAt,
                stale,
                cur,
                Collections.unmodifiableList(hourly),
                Collections.unmodifiableList(daily),
                Collections.unmodifiableList(hints)
        );
    }

    private static Current parseCurrent(JSONObject cur) {
        if (cur == null) return null;
        Boolean isDay = cur.isNull("is_day") ? null : cur.optBoolean("is_day", true);
        long tsMs = cur.isNull("ts") ? 0L : Math.round(cur.optDouble("ts", 0.0) * 1000.0);
        Integer code = cur.isNull("code") ? null : cur.optInt("code");
        return new Current(
                optDouble(cur, "temp"),
                optDouble(cur, "feels_like"),
                optDouble(cur, "humidity"),
                optDouble(cur, "wind"),
                optDouble(cur, "wind_dir"),
                optDouble(cur, "uv"),
                optDouble(cur, "cloud"),
                optDouble(cur, "visibility"),
                optDouble(cur, "precip"),
                code,
                optText(cur, "label"),
                optText(cur, "icon"),
                isDay,
                tsMs,
                optText(cur, "moon_phase"),
                optDouble(cur, "moon_illumination")
        );
    }

    private static List<String> parseStringList(JSONArray arr) {
        if (arr == null || arr.length() == 0) return Collections.emptyList();
        List<String> out = new ArrayList<>(arr.length());
        for (int i = 0; i < arr.length(); i++) {
            String s = arr.optString(i, "");
            if (s != null && !s.trim().isEmpty() && !"null".equals(s)) {
                out.add(s.trim());
            }
        }
        return Collections.unmodifiableList(out);
    }

    public String firstHint() {
        return hints.isEmpty() ? "" : hints.get(0);
    }

    public DayPoint today() {
        return daily.isEmpty() ? null : daily.get(0);
    }

    public boolean isCurrentlyDay(long nowMs) {
        DayPoint today = today();
        long sr = today == null ? 0L : today.sunriseMs;
        long ss = today == null ? 0L : today.sunsetMs;
        Boolean flag = current == null ? null : current.isDay;
        return WeatherWidgetTiers.isDaytime(flag, nowMs, sr, ss);
    }

    public String currentMoonPhase() {
        DayPoint today = today();
        if (today != null && !today.moonPhase.isEmpty()) return today.moonPhase;
        if (current != null && !current.moonPhase.isEmpty()) return current.moonPhase;
        return "First Quarter";
    }

    public static String formatTemp(Double value) {
        if (value == null || Double.isNaN(value) || Double.isInfinite(value)) return "-";
        return Math.round(value) + "°";
    }

    private static long parseIso(String iso, TimeZone tz) {
        if (iso == null || iso.isEmpty()) return 0L;
        String normalized = iso.length() == 16 && (iso.charAt(10) == 'T' || iso.charAt(10) == ' ')
                ? iso + ":00" : iso;
        return WidgetTime.parse(normalized, tz);
    }

    private static Double optDouble(JSONObject o, String key) {
        if (o == null || o.isNull(key)) return null;
        double v = o.optDouble(key, Double.NaN);
        return Double.isNaN(v) || Double.isInfinite(v) ? null : v;
    }

    private static String optText(JSONObject o, String key) {
        if (o == null || o.isNull(key)) return "";
        String s = o.optString(key, "");
        return "null".equals(s) ? "" : s.trim();
    }
}
