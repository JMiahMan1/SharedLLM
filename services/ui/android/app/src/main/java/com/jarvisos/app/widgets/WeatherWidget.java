package com.jarvisos.app.widgets;

import android.appwidget.AppWidgetManager;
import android.appwidget.AppWidgetProvider;
import android.content.Context;
import android.content.Intent;
import android.graphics.Bitmap;
import android.os.Build;
import android.os.Bundle;
import android.text.format.DateFormat;
import android.util.SizeF;
import android.view.View;
import android.widget.RemoteViews;
import com.jarvisos.app.R;
import com.jarvisos.app.widgets.WeatherWidgetTiers.Tier;
import java.util.LinkedHashMap;
import java.util.Locale;
import java.util.Map;
import java.util.TimeZone;
import org.json.JSONObject;

/**
 * Scalable Jarvis home-screen weather widget (1x1 up to 5x4+).
 * Uses a static layered scene background derived from {@link WeatherScene},
 * day/night &amp; moon-phase glyphs, 12/24h system time formatting, and
 * responsive layouts on Android 12+ as well as options-based sizing on Android 9-11.
 */
public class WeatherWidget extends AppWidgetProvider {

    private static final int[] H_TIME = {R.id.wx_h1_time, R.id.wx_h2_time, R.id.wx_h3_time, R.id.wx_h4_time, R.id.wx_h5_time};
    private static final int[] H_ICON = {R.id.wx_h1_icon, R.id.wx_h2_icon, R.id.wx_h3_icon, R.id.wx_h4_icon, R.id.wx_h5_icon};
    private static final int[] H_TEMP = {R.id.wx_h1_temp, R.id.wx_h2_temp, R.id.wx_h3_temp, R.id.wx_h4_temp, R.id.wx_h5_temp};

    private static final int[] D_ROW = {R.id.wx_d1_row, R.id.wx_d2_row, R.id.wx_d3_row, R.id.wx_d4_row, R.id.wx_d5_row};
    private static final int[] D_DAY = {R.id.wx_d1_day, R.id.wx_d2_day, R.id.wx_d3_day, R.id.wx_d4_day, R.id.wx_d5_day};
    private static final int[] D_RAIN = {R.id.wx_d1_rain, R.id.wx_d2_rain, R.id.wx_d3_rain, R.id.wx_d4_rain, R.id.wx_d5_rain};
    private static final int[] D_ICON = {R.id.wx_d1_icon, R.id.wx_d2_icon, R.id.wx_d3_icon, R.id.wx_d4_icon, R.id.wx_d5_icon};
    private static final int[] D_RANGE = {R.id.wx_d1_range, R.id.wx_d2_range, R.id.wx_d3_range, R.id.wx_d4_range, R.id.wx_d5_range};

    private static final int[] MOON_ICONS = {
            R.drawable.wx_moon_0, R.drawable.wx_moon_1, R.drawable.wx_moon_2, R.drawable.wx_moon_3,
            R.drawable.wx_moon_4, R.drawable.wx_moon_5, R.drawable.wx_moon_6, R.drawable.wx_moon_7
    };

    static final class Snapshot {
        final WeatherForecast forecast;
        final WeatherScene scene;
        final Bitmap background;
        final String error;
        final long nowMs;

        Snapshot(WeatherForecast forecast, WeatherScene scene, Bitmap background, String error, long nowMs) {
            this.forecast = forecast;
            this.scene = scene;
            this.background = background;
            this.error = error;
            this.nowMs = nowMs;
        }
    }

    @Override
    public void onUpdate(Context context, AppWidgetManager mgr, int[] ids) {
        WidgetUpdater.pushWeather(context);
        WidgetAlarm.schedule(context);
    }

    @Override
    public void onAppWidgetOptionsChanged(Context context, AppWidgetManager mgr, int appWidgetId, Bundle newOptions) {
        super.onAppWidgetOptionsChanged(context, mgr, appWidgetId, newOptions);
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.S) {
            WidgetUpdater.pushWeather(context);
        }
    }

    @Override
    public void onReceive(Context context, Intent intent) {
        super.onReceive(context, intent);
        if (AppWidgetManager.ACTION_APPWIDGET_UPDATE.equals(intent.getAction())) {
            WidgetUpdater.pushWeather(context);
        }
    }

    static Snapshot fetchSnapshot(Context context) {
        long nowMs = System.currentTimeMillis();
        if (WidgetApi.apiKey(context) == null) {
            WeatherScene fallback = WeatherScene.forForecast(null, nowMs);
            return new Snapshot(null, fallback, WeatherSceneRenderer.render(fallback), "Sign in to Jarvis OS", nowMs);
        }
        try {
            JSONObject raw = WidgetApi.get(context, "/api/weather");
            WeatherForecast fc = WeatherForecast.parse(raw);
            if (fc == null || fc.current == null) {
                WeatherScene fallback = WeatherScene.forForecast(null, nowMs);
                return new Snapshot(null, fallback, WeatherSceneRenderer.render(fallback), "Forecast unavailable", nowMs);
            }
            WeatherScene scene = WeatherScene.forForecast(fc, nowMs);
            return new Snapshot(fc, scene, WeatherSceneRenderer.render(scene), null, nowMs);
        } catch (Exception e) {
            String msg = WidgetApi.problem(e);
            if ("Not set up yet".equals(msg)) {
                msg = "Set a home location in Jarvis to see the weather";
            }
            WeatherScene fallback = WeatherScene.forForecast(null, nowMs);
            return new Snapshot(null, fallback, WeatherSceneRenderer.render(fallback), msg, nowMs);
        }
    }

    static RemoteViews build(Context context) {
        return buildForOptions(context, fetchSnapshot(context), null);
    }

    static RemoteViews buildForOptions(Context context, Snapshot snap, Bundle options) {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            Map<SizeF, RemoteViews> map = new LinkedHashMap<>();
            for (Tier tier : Tier.values()) {
                float[] min = WeatherWidgetTiers.minSizeDp(tier);
                map.put(new SizeF(min[0], min[1]), buildTier(context, snap, tier));
            }
            return new RemoteViews(map);
        }
        float w = options == null ? 250f : options.getInt(AppWidgetManager.OPTION_APPWIDGET_MIN_WIDTH, 250);
        float h = options == null ? 140f : Math.max(
                options.getInt(AppWidgetManager.OPTION_APPWIDGET_MIN_HEIGHT, 140),
                options.getInt(AppWidgetManager.OPTION_APPWIDGET_MAX_HEIGHT, 0));
        return buildTier(context, snap, WeatherWidgetTiers.chooseTier(w, h));
    }

    private static RemoteViews buildTier(Context context, Snapshot snap, Tier tier) {
        RemoteViews views = new RemoteViews(context.getPackageName(), layoutFor(tier));
        views.setImageViewBitmap(R.id.wx_scene_bg, snap.background);
        views.setOnClickPendingIntent(R.id.wx_root, WidgetUpdater.openPathPendingIntent(context, "/weather", 7220));
        if (hasRefresh(tier)) {
            views.setOnClickPendingIntent(R.id.wx_refresh, WidgetUpdater.refreshPendingIntent(context));
        }

        if (snap.error != null || snap.forecast == null || snap.forecast.current == null) {
            views.setViewVisibility(R.id.wx_content, View.GONE);
            views.setViewVisibility(R.id.wx_status, View.VISIBLE);
            views.setTextViewText(R.id.wx_status, snap.error != null ? snap.error : "Forecast unavailable");
            return views;
        }

        views.setViewVisibility(R.id.wx_content, View.VISIBLE);
        views.setViewVisibility(R.id.wx_status, View.GONE);

        WeatherForecast fc = snap.forecast;
        WeatherForecast.Current cur = fc.current;
        WeatherForecast.DayPoint today = fc.today();
        boolean day = fc.isCurrentlyDay(snap.nowMs);
        String moonPhase = fc.currentMoonPhase();
        boolean is24Hour = DateFormat.is24HourFormat(context);
        TimeZone tz = fc.forecastTimeZone;

        // Current glyph + temperature (all tiers)
        views.setImageViewResource(R.id.wx_now_icon, icon(cur.icon, day, moonPhase));
        views.setInt(R.id.wx_now_icon, "setColorFilter", iconTint(cur.icon, day));
        views.setTextViewText(R.id.wx_temp, WeatherForecast.formatTemp(cur.temp));

        if (tier == Tier.TINY_1X1) {
            return views;
        }

        if (hasTitle(tier)) {
            views.setTextViewText(R.id.wx_title,
                    tier == Tier.COMPACT_2X1 ? fc.locationName : fc.locationName.toUpperCase(Locale.ROOT));
        }

        if (hasRange(tier) && today != null) {
            String hiLo = "H " + WeatherForecast.formatTemp(today.high) + "  L " + WeatherForecast.formatTemp(today.low);
            if (tier != Tier.COMPACT_2X1 && today.precipProb != null && today.precipProb > 0) {
                hiLo += ", " + Math.round(today.precipProb) + "% rain";
            }
            views.setTextViewText(R.id.wx_range, hiLo);
        }

        if (hasCacheAge(tier)) {
            String age = WeatherWidgetTiers.cacheAgeLabel(fc.fetchedAtSeconds, fc.stale, snap.nowMs);
            views.setViewVisibility(R.id.wx_cache_age, age.isEmpty() ? View.GONE : View.VISIBLE);
            views.setTextViewText(R.id.wx_cache_age, age);
        }

        if (hasDetails(tier)) {
            views.setTextViewText(R.id.wx_label, cur.label);
            String feels = "Feels " + WeatherForecast.formatTemp(cur.feelsLike);
            if (tier == Tier.SQUARE_2X2 && today != null) {
                feels += ", H " + WeatherForecast.formatTemp(today.high) + " L " + WeatherForecast.formatTemp(today.low);
            } else if (cur.wind != null) {
                feels += ", Wind " + Math.round(cur.wind) + " " + fc.windUnit;
            }
            views.setTextViewText(R.id.wx_feels, feels);

            String hint = fc.firstHint();
            views.setViewVisibility(R.id.wx_hint, hint.isEmpty() ? View.GONE : View.VISIBLE);
            views.setTextViewText(R.id.wx_hint, hint);
        }

        if (hasHours(tier)) {
            int maxHours = tier == Tier.WIDE_3X1 ? 4 : H_TIME.length;
            bindHourly(views, fc, snap.nowMs, tz, is24Hour, maxHours);
        }

        if (tier == Tier.LARGE_4X3 || tier == Tier.XLARGE_5X4) {
            bindAstroAndDaily(views, fc, snap.nowMs, tz, is24Hour);
        }

        if (tier == Tier.XLARGE_5X4) {
            StringBuilder extra = new StringBuilder();
            if (cur.uv != null) {
                extra.append("UV ").append(String.format(Locale.US, "%.1f", cur.uv));
            }
            if (cur.wind != null) {
                if (extra.length() > 0) extra.append(" | ");
                String dir = WeatherWidgetTiers.compassDirection(cur.windDir);
                extra.append("Wind ").append(Math.round(cur.wind)).append(" ").append(fc.windUnit);
                if (!dir.isEmpty()) extra.append(" ").append(dir);
            }
            if (cur.humidity != null) {
                if (extra.length() > 0) extra.append(" | ");
                extra.append("Humidity ").append(Math.round(cur.humidity)).append("%");
            }
            views.setViewVisibility(R.id.wx_uv_wind, extra.length() == 0 ? View.GONE : View.VISIBLE);
            views.setTextViewText(R.id.wx_uv_wind, extra.toString());
        }

        return views;
    }

    private static void bindHourly(RemoteViews views, WeatherForecast fc, long nowMs,
                                   TimeZone tz, boolean is24Hour, int maxHours) {
        int shown = 0;
        for (int i = 0; i < fc.hourly.size() && shown < maxHours; i++) {
            WeatherForecast.HourPoint h = fc.hourly.get(i);
            if (h.tsMs <= 0 || h.tsMs < nowMs - 30 * 60_000L) continue;
            boolean hDay = h.isDay != null ? h.isDay : isHourDay(h.tsMs, tz);
            views.setTextViewText(H_TIME[shown], WeatherWidgetTiers.formatHourLabel(h.tsMs, tz, is24Hour, shown == 0));
            views.setImageViewResource(H_ICON[shown], icon(h.icon, hDay, fc.currentMoonPhase()));
            views.setInt(H_ICON[shown], "setColorFilter", iconTint(h.icon, hDay));
            views.setTextViewText(H_TEMP[shown], WeatherForecast.formatTemp(h.temp));
            shown++;
        }
        views.setViewVisibility(R.id.wx_hours, shown == 0 ? View.GONE : View.VISIBLE);
    }

    private static void bindAstroAndDaily(RemoteViews views, WeatherForecast fc, long nowMs,
                                          TimeZone tz, boolean is24Hour) {
        WeatherForecast.DayPoint today = fc.today();
        if (today != null) {
            views.setTextViewText(R.id.wx_sunrise_time, WeatherWidgetTiers.formatClock(today.sunriseMs, tz, is24Hour));
            views.setTextViewText(R.id.wx_sunset_time, WeatherWidgetTiers.formatClock(today.sunsetMs, tz, is24Hour));
        }
        String moon = fc.currentMoonPhase();
        views.setImageViewResource(R.id.wx_moon_icon, moonIcon(moon));
        views.setTextViewText(R.id.wx_moon_label, moon);

        int count = Math.min(D_ROW.length, fc.daily.size());
        for (int i = 0; i < D_ROW.length; i++) {
            if (i >= count) {
                views.setViewVisibility(D_ROW[i], View.GONE);
                continue;
            }
            WeatherForecast.DayPoint d = fc.daily.get(i);
            views.setViewVisibility(D_ROW[i], View.VISIBLE);
            views.setTextViewText(D_DAY[i], d.tsMs > 0 ? WidgetTime.day(d.tsMs, nowMs, tz) : d.date);
            String rain = "";
            if (d.precipProb != null && d.precipProb >= 15) {
                String unit = "snow".equals(d.icon) || "sleet".equals(d.icon) ? "% snow" : "% rain";
                rain = Math.round(d.precipProb) + unit;
            }
            views.setTextViewText(D_RAIN[i], rain);
            views.setImageViewResource(D_ICON[i], icon(d.icon, true, moon));
            views.setInt(D_ICON[i], "setColorFilter", iconTint(d.icon, true));
            views.setTextViewText(D_RANGE[i],
                    WeatherForecast.formatTemp(d.low) + " / " + WeatherForecast.formatTemp(d.high));
        }
        views.setViewVisibility(R.id.wx_daily, count == 0 ? View.GONE : View.VISIBLE);
    }

    private static boolean isHourDay(long tsMs, TimeZone tz) {
        java.util.Calendar c = java.util.Calendar.getInstance(tz, Locale.US);
        c.setTimeInMillis(tsMs);
        int hr = c.get(java.util.Calendar.HOUR_OF_DAY);
        return hr >= 6 && hr < 19;
    }

    static int icon(String name, boolean day, String moonPhase) {
        switch (name == null ? "" : name) {
            case "clear": return day ? R.drawable.wx_clear : moonIcon(moonPhase);
            case "partly_cloudy": return day ? R.drawable.wx_partly : moonIcon(moonPhase);
            case "fog": return R.drawable.wx_fog;
            case "drizzle": case "rain": return R.drawable.wx_rain;
            case "sleet": case "snow": return R.drawable.wx_snow;
            case "storm": return R.drawable.wx_storm;
            default: return R.drawable.wx_cloudy;
        }
    }

    static int moonIcon(String moonPhase) {
        int idx = WeatherWidgetTiers.moonPhaseIndex(moonPhase);
        return MOON_ICONS[Math.max(0, Math.min(MOON_ICONS.length - 1, idx))];
    }

    static int iconTint(String name, boolean day) {
        switch (name == null ? "" : name) {
            case "clear": return day ? 0xFFFDE68A : 0xFFF1F5F9;
            case "partly_cloudy": return day ? 0xFFFDE68A : 0xFFCBD5E1;
            case "drizzle": case "rain": return 0xFF93C5FD;
            case "sleet": case "snow": return 0xFFE0F2FE;
            case "storm": return 0xFFDDD6FE;
            default: return 0xFFCBD5E1;
        }
    }

    private static int layoutFor(Tier tier) {
        switch (tier) {
            case TINY_1X1: return R.layout.widget_weather_1x1;
            case COMPACT_2X1: return R.layout.widget_weather_2x1;
            case SQUARE_2X2: return R.layout.widget_weather_2x2;
            case WIDE_3X1: return R.layout.widget_weather_3x1;
            case MEDIUM_4X2: return R.layout.widget_weather;
            case LARGE_4X3: return R.layout.widget_weather_4x3;
            case XLARGE_5X4: return R.layout.widget_weather_5x4;
            default: return R.layout.widget_weather;
        }
    }

    private static boolean hasRefresh(Tier t) {
        return t == Tier.SQUARE_2X2 || t == Tier.MEDIUM_4X2 || t == Tier.LARGE_4X3 || t == Tier.XLARGE_5X4;
    }

    private static boolean hasTitle(Tier t) {
        return t == Tier.COMPACT_2X1 || hasRefresh(t);
    }

    private static boolean hasRange(Tier t) {
        return t == Tier.COMPACT_2X1 || t == Tier.MEDIUM_4X2 || t == Tier.LARGE_4X3 || t == Tier.XLARGE_5X4;
    }

    private static boolean hasCacheAge(Tier t) {
        return hasRefresh(t);
    }

    private static boolean hasDetails(Tier t) {
        return hasRefresh(t);
    }

    private static boolean hasHours(Tier t) {
        return t == Tier.WIDE_3X1 || t == Tier.MEDIUM_4X2 || t == Tier.LARGE_4X3 || t == Tier.XLARGE_5X4;
    }
}
