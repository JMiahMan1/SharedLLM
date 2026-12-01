package com.jarvisos.app.widgets;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertNotNull;
import static org.junit.Assert.assertNull;
import static org.junit.Assert.assertTrue;

import com.jarvisos.app.widgets.WeatherWidgetTiers.Tier;
import java.util.TimeZone;
import org.json.JSONArray;
import org.json.JSONObject;
import org.junit.Test;

/**
 * Pure JVM unit tests for the scalable WeatherWidget rules:
 * size-tier selection, 12/24h time formatting, day/night &amp; moon phase glyphs,
 * extended forecast parsing with missing optional fields, and scene/gradient rules.
 */
public class WeatherWidgetRulesTest {

    private static final TimeZone DENVER = TimeZone.getTimeZone("America/Denver");

    @Test
    public void tierChooserCoversAllSizeBoundaries() {
        assertEquals(Tier.TINY_1X1, WeatherWidgetTiers.chooseTier(0f, 0f));
        assertEquals(Tier.TINY_1X1, WeatherWidgetTiers.chooseTier(55f, 55f));
        assertEquals(Tier.TINY_1X1, WeatherWidgetTiers.chooseTier(109f, 104f));
        assertEquals(Tier.TINY_1X1, WeatherWidgetTiers.chooseTier(90f, 150f));
        assertEquals(Tier.TINY_1X1, WeatherWidgetTiers.chooseTier(90f, 250f));

        assertEquals(Tier.COMPACT_2X1, WeatherWidgetTiers.chooseTier(110f, 55f));
        assertEquals(Tier.COMPACT_2X1, WeatherWidgetTiers.chooseTier(184f, 104f));

        assertEquals(Tier.WIDE_3X1, WeatherWidgetTiers.chooseTier(185f, 55f));
        assertEquals(Tier.WIDE_3X1, WeatherWidgetTiers.chooseTier(280f, 90f));

        assertEquals(Tier.SQUARE_2X2, WeatherWidgetTiers.chooseTier(110f, 105f));
        assertEquals(Tier.SQUARE_2X2, WeatherWidgetTiers.chooseTier(219f, 179f));
        assertEquals(Tier.SQUARE_2X2, WeatherWidgetTiers.chooseTier(180f, 220f));

        assertEquals(Tier.MEDIUM_4X2, WeatherWidgetTiers.chooseTier(220f, 105f));
        assertEquals(Tier.MEDIUM_4X2, WeatherWidgetTiers.chooseTier(290f, 179f));

        assertEquals(Tier.LARGE_4X3, WeatherWidgetTiers.chooseTier(220f, 180f));
        assertEquals(Tier.LARGE_4X3, WeatherWidgetTiers.chooseTier(299f, 259f));
        assertEquals(Tier.LARGE_4X3, WeatherWidgetTiers.chooseTier(250f, 280f));

        assertEquals(Tier.XLARGE_5X4, WeatherWidgetTiers.chooseTier(300f, 260f));
        assertEquals(Tier.XLARGE_5X4, WeatherWidgetTiers.chooseTier(360f, 320f));
    }

    @Test
    public void timeFormattingRespects12And24HourSettings() {
        long morning = WidgetTime.parse("2026-11-08T06:05:00", DENVER);
        long afternoon = WidgetTime.parse("2026-11-08T14:30:00", DENVER);
        long midnight = WidgetTime.parse("2026-11-08T00:00:00", DENVER);

        assertEquals("Now", WeatherWidgetTiers.formatHourLabel(morning, DENVER, false, true));
        assertEquals("Now", WeatherWidgetTiers.formatHourLabel(morning, DENVER, true, true));

        assertEquals("6a", WeatherWidgetTiers.formatHourLabel(morning, DENVER, false, false));
        assertEquals("06:00", WeatherWidgetTiers.formatHourLabel(morning, DENVER, true, false));

        assertEquals("2p", WeatherWidgetTiers.formatHourLabel(afternoon, DENVER, false, false));
        assertEquals("14:00", WeatherWidgetTiers.formatHourLabel(afternoon, DENVER, true, false));

        assertEquals("12a", WeatherWidgetTiers.formatHourLabel(midnight, DENVER, false, false));
        assertEquals("00:00", WeatherWidgetTiers.formatHourLabel(midnight, DENVER, true, false));

        assertEquals("6:05 AM", WeatherWidgetTiers.formatClock(morning, DENVER, false));
        assertEquals("06:05", WeatherWidgetTiers.formatClock(morning, DENVER, true));
        assertEquals("2:30 PM", WeatherWidgetTiers.formatClock(afternoon, DENVER, false));
        assertEquals("14:30", WeatherWidgetTiers.formatClock(afternoon, DENVER, true));
        assertEquals("--", WeatherWidgetTiers.formatClock(0L, DENVER, false));
    }

    @Test
    public void dayNightGlyphAndMoonPhaseAndCompass() {
        long sr = WidgetTime.parse("2026-11-08T06:35:00", DENVER);
        long ss = WidgetTime.parse("2026-11-08T16:50:00", DENVER);
        long noon = WidgetTime.parse("2026-11-08T12:00:00", DENVER);
        long night = WidgetTime.parse("2026-11-08T21:00:00", DENVER);

        assertTrue(WeatherWidgetTiers.isDaytime(false, noon, sr, ss));
        assertFalse(WeatherWidgetTiers.isDaytime(true, night, sr, ss));
        // Falls back to is_day when sunrise/sunset are missing
        assertTrue(WeatherWidgetTiers.isDaytime(true, noon, 0L, 0L));
        assertFalse(WeatherWidgetTiers.isDaytime(false, noon, 0L, 0L));

        assertEquals(0, WeatherWidgetTiers.moonPhaseIndex("New Moon"));
        assertEquals(2, WeatherWidgetTiers.moonPhaseIndex("First Quarter"));
        assertEquals(4, WeatherWidgetTiers.moonPhaseIndex("Full Moon"));
        assertEquals(7, WeatherWidgetTiers.moonPhaseIndex("Waning Crescent"));

        assertEquals("N", WeatherWidgetTiers.compassDirection(0.0));
        assertEquals("NE", WeatherWidgetTiers.compassDirection(45.0));
        assertEquals("W", WeatherWidgetTiers.compassDirection(270.0));
        assertEquals("N", WeatherWidgetTiers.compassDirection(359.0));
        assertEquals("", WeatherWidgetTiers.compassDirection(null));

        long nowMs = 1_700_003_600_000L;
        assertEquals("", WeatherWidgetTiers.cacheAgeLabel(nowMs / 1000L - 300, false, nowMs));
        assertEquals("Updated 45m ago", WeatherWidgetTiers.cacheAgeLabel(nowMs / 1000L - 2700, false, nowMs));
        assertEquals("Stale · 2h ago", WeatherWidgetTiers.cacheAgeLabel(nowMs / 1000L - 7200, true, nowMs));
    }

    @Test
    public void parsesExtendedForecastAndHandlesMissingOptionalFields() throws Exception {
        JSONObject full = new JSONObject()
                .put("location", new JSONObject().put("name", "Denver"))
                .put("utc_offset_seconds", -25200)
                .put("units", new JSONObject().put("system", "imperial").put("temp", "°F").put("wind", "mph"))
                .put("fetched_at", 1700000000)
                .put("stale", false)
                .put("hints", new JSONArray().put("Rain likely 2 PM–5 PM."))
                .put("current", new JSONObject()
                        .put("temp", 64.4)
                        .put("feels_like", 61.2)
                        .put("wind", 11.4)
                        .put("wind_dir", 225)
                        .put("uv", 5.6)
                        .put("cloud", 20)
                        .put("icon", "partly_cloudy")
                        .put("label", "Partly cloudy")
                        .put("is_day", true))
                .put("hourly", new JSONArray()
                        .put(new JSONObject().put("time", "2026-11-08T13:00").put("temp", 65).put("icon", "partly_cloudy").put("precip_prob", 10)))
                .put("daily", new JSONArray()
                        .put(new JSONObject()
                                .put("date", "2026-11-08")
                                .put("high", 68)
                                .put("low", 41)
                                .put("precip_prob", 35)
                                .put("icon", "rain")
                                .put("sunrise", "2026-11-08T06:35")
                                .put("sunset", "2026-11-08T16:50")
                                .put("moon_phase", "Waxing Gibbous")
                                .put("moon_illumination", 78.5)));

        WeatherForecast fc = WeatherForecast.parse(full);
        assertNotNull(fc);
        assertEquals("Denver", fc.locationName);
        assertEquals(-25200, fc.utcOffsetSeconds);
        assertEquals("64°", WeatherForecast.formatTemp(fc.current.temp));
        assertEquals("SW", WeatherWidgetTiers.compassDirection(fc.current.windDir));
        assertEquals(5.6, fc.current.uv, 0.01);
        assertEquals("Rain likely 2 PM–5 PM.", fc.firstHint());
        assertEquals(1, fc.hourly.size());
        assertEquals(1, fc.daily.size());
        assertEquals("Waxing Gibbous", fc.currentMoonPhase());
        assertTrue(fc.daily.get(0).sunriseMs > 0);

        // Minimal / legacy payload with missing optional fields
        JSONObject minimal = new JSONObject()
                .put("current", new JSONObject().put("temp", 50).put("icon", "clear"));
        WeatherForecast minFc = WeatherForecast.parse(minimal);
        assertNotNull(minFc);
        assertEquals("Weather", minFc.locationName);
        assertEquals("imperial", minFc.unitSystem);
        assertNull(minFc.current.uv);
        assertNull(minFc.current.windDir);
        assertEquals("", minFc.firstHint());
        assertTrue(minFc.hourly.isEmpty());
        assertTrue(minFc.daily.isEmpty());
        assertEquals("-", WeatherForecast.formatTemp(null));
    }

    @Test
    public void sceneRulesChooseGradientPhaseStarsAndPrecipitation() throws Exception {
        JSONObject base = new JSONObject()
                .put("utc_offset_seconds", -25200)
                .put("units", new JSONObject().put("system", "imperial"))
                .put("daily", new JSONArray().put(new JSONObject()
                        .put("date", "2026-11-08")
                        .put("sunrise", "2026-11-08T06:30")
                        .put("sunset", "2026-11-08T17:00")
                        .put("moon_phase", "Full Moon")
                        .put("moon_illumination", 99.0)));

        TimeZone tz = TimeZone.getTimeZone("GMT-07:00");

        // Clear day
        base.put("current", new JSONObject().put("icon", "clear").put("cloud", 5).put("is_day", true));
        WeatherScene dayScene = WeatherScene.forForecast(WeatherForecast.parse(base), WidgetTime.parse("2026-11-08T12:00:00", tz));
        assertEquals(WeatherScene.Phase.DAY, dayScene.phase);
        assertEquals(WeatherScene.CelestialBody.SUN, dayScene.celestialBody);
        assertFalse(dayScene.starsVisible);
        assertEquals(0xFF0C3B66, dayScene.sky.top);

        // Dawn
        WeatherScene dawnScene = WeatherScene.forForecast(WeatherForecast.parse(base), WidgetTime.parse("2026-11-08T06:40:00", tz));
        assertEquals(WeatherScene.Phase.DAWN, dawnScene.phase);
        assertEquals(0xFF161B3A, dawnScene.sky.top);
        assertTrue(dawnScene.twilightWeight > 0.7);

        // Dusk
        WeatherScene duskScene = WeatherScene.forForecast(WeatherForecast.parse(base), WidgetTime.parse("2026-11-08T17:10:00", tz));
        assertEquals(WeatherScene.Phase.DUSK, duskScene.phase);
        assertEquals(0xFF111633, duskScene.sky.top);

        // Clear night -> stars visible + moon
        base.put("current", new JSONObject().put("icon", "clear").put("cloud", 10).put("is_day", false));
        WeatherScene nightScene = WeatherScene.forForecast(WeatherForecast.parse(base), WidgetTime.parse("2026-11-08T22:00:00", tz));
        assertEquals(WeatherScene.Phase.NIGHT, nightScene.phase);
        assertEquals(WeatherScene.CelestialBody.MOON, nightScene.celestialBody);
        assertTrue(nightScene.starsVisible);
        assertEquals("Full Moon", nightScene.moonPhase);
        assertEquals(0xFF060A17, nightScene.sky.top);

        // Storm -> thunder & rain
        base.put("current", new JSONObject().put("icon", "storm").put("code", 95).put("cloud", 95).put("precip", 0.3));
        WeatherScene stormScene = WeatherScene.forForecast(WeatherForecast.parse(base), WidgetTime.parse("2026-11-08T14:00:00", tz));
        assertTrue(stormScene.thunderActive);
        assertEquals(WeatherScene.PrecipKind.RAIN, stormScene.precipKind);
        assertFalse(stormScene.starsVisible);
        assertEquals(0xFF0B1020, stormScene.sky.top);
    }
}
