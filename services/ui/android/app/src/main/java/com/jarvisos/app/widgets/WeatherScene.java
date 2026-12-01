package com.jarvisos.app.widgets;

/**
 * Pure port of {@code sceneFor} from {@code services/ui/src/lib/weather.ts}.
 * Derives a deterministic sky/weather scene descriptor (time-of-day phase,
 * palette colors, sun/moon arc position, moon phase, stars, clouds,
 * precipitation, thunder, and fog) for both JVM tests and Android rendering.
 */
public final class WeatherScene {

    public enum Phase { NIGHT, DAWN, DAY, DUSK }
    public enum PrecipKind { NONE, DRIZZLE, RAIN, SLEET, SNOW }
    public enum CelestialBody { SUN, MOON }

    public static final class Palette {
        public final int top;
        public final int mid;
        public final int bottom;
        public final int horizonGlow;

        public Palette(int top, int mid, int bottom, int horizonGlow) {
            this.top = top;
            this.mid = mid;
            this.bottom = bottom;
            this.horizonGlow = horizonGlow;
        }
    }

    public final Phase phase;
    public final double twilightWeight;
    public final Palette sky;
    public final CelestialBody celestialBody;
    public final double celestialPosition;
    public final String moonPhase;
    public final double moonIllumination;
    public final boolean starsVisible;
    public final double starsOpacity;
    public final double cloudCover;
    public final int cloudCount;
    public final double cloudOpacity;
    public final boolean stormy;
    public final PrecipKind precipKind;
    public final double precipIntensity;
    public final boolean thunderActive;
    public final double thunderIntensity;
    public final boolean fogActive;
    public final double fogOpacity;

    private WeatherScene(Phase phase, double twilightWeight, Palette sky,
                         CelestialBody celestialBody, double celestialPosition,
                         String moonPhase, double moonIllumination,
                         boolean starsVisible, double starsOpacity,
                         double cloudCover, int cloudCount, double cloudOpacity, boolean stormy,
                         PrecipKind precipKind, double precipIntensity,
                         boolean thunderActive, double thunderIntensity,
                         boolean fogActive, double fogOpacity) {
        this.phase = phase;
        this.twilightWeight = twilightWeight;
        this.sky = sky;
        this.celestialBody = celestialBody;
        this.celestialPosition = celestialPosition;
        this.moonPhase = moonPhase;
        this.moonIllumination = moonIllumination;
        this.starsVisible = starsVisible;
        this.starsOpacity = starsOpacity;
        this.cloudCover = cloudCover;
        this.cloudCount = cloudCount;
        this.cloudOpacity = cloudOpacity;
        this.stormy = stormy;
        this.precipKind = precipKind;
        this.precipIntensity = precipIntensity;
        this.thunderActive = thunderActive;
        this.thunderIntensity = thunderIntensity;
        this.fogActive = fogActive;
        this.fogOpacity = fogOpacity;
    }

    public static WeatherScene forForecast(WeatherForecast forecast, long nowMs) {
        WeatherForecast.Current cur = forecast == null ? null : forecast.current;
        WeatherForecast.DayPoint today = forecast == null ? null : forecast.today();
        WeatherForecast.DayPoint tomorrow = forecast != null && forecast.daily.size() > 1 ? forecast.daily.get(1) : null;

        long tSec = nowMs > 0 ? nowMs / 1000L
                : (cur != null && cur.tsMs > 0 ? cur.tsMs / 1000L
                : (forecast != null && forecast.fetchedAtSeconds > 0 ? forecast.fetchedAtSeconds
                : System.currentTimeMillis() / 1000L));

        Long sunriseSec = today != null && today.sunriseMs > 0 ? Long.valueOf(today.sunriseMs / 1000L) : null;
        Long sunsetSec = today != null && today.sunsetMs > 0 ? Long.valueOf(today.sunsetMs / 1000L) : null;
        Long nextSunriseSec = null;
        if (tomorrow != null && tomorrow.sunriseMs > 0) {
            nextSunriseSec = tomorrow.sunriseMs / 1000L;
        } else if (sunriseSec != null) {
            nextSunriseSec = sunriseSec + 86400L;
        }

        long twilightWindow = 3600L;
        boolean isDayBySun = (sunriseSec != null && sunsetSec != null && sunsetSec > sunriseSec)
                ? (tSec >= sunriseSec && tSec <= sunsetSec)
                : (cur == null || cur.isDay == null || cur.isDay);

        Phase phase = isDayBySun ? Phase.DAY : Phase.NIGHT;
        double twilightWeight = 0.0;
        if (sunriseSec != null && Math.abs(tSec - sunriseSec) <= twilightWindow) {
            phase = Phase.DAWN;
            twilightWeight = clamp01(1.0 - Math.abs(tSec - sunriseSec) / (double) twilightWindow);
        } else if (sunsetSec != null && Math.abs(tSec - sunsetSec) <= twilightWindow) {
            phase = Phase.DUSK;
            twilightWeight = clamp01(1.0 - Math.abs(tSec - sunsetSec) / (double) twilightWindow);
        }

        double arcPosition = 0.5;
        if (isDayBySun) {
            if (sunriseSec != null && sunsetSec != null && sunsetSec > sunriseSec) {
                arcPosition = clamp01((tSec - sunriseSec) / (double) (sunsetSec - sunriseSec));
            }
        } else if (sunsetSec != null && sunriseSec != null) {
            if (tSec >= sunsetSec && nextSunriseSec != null && nextSunriseSec > sunsetSec) {
                arcPosition = clamp01((tSec - sunsetSec) / (double) (nextSunriseSec - sunsetSec));
            } else {
                long prevSunsetSec = sunsetSec - 86400L;
                if (sunriseSec > prevSunsetSec) {
                    arcPosition = clamp01((tSec - prevSunsetSec) / (double) (sunriseSec - prevSunsetSec));
                }
            }
        }

        String moonPhase = forecast != null ? forecast.currentMoonPhase() : "First Quarter";
        double moonIllum = today != null && today.moonIllumination != null ? today.moonIllumination
                : (cur != null && cur.moonIllumination != null ? cur.moonIllumination : 50.0);

        String icon = cur == null ? "cloudy" : (cur.icon.isEmpty() ? "cloudy" : cur.icon);
        Double rawCloud = cur != null && cur.cloud != null ? cur.cloud : (today != null ? today.cloud : null);
        double cover = rawCloud != null ? clamp01(rawCloud / 100.0) : defaultCloudCover(icon);

        boolean stormy = "storm".equals(icon) || (cur != null && cur.code != null
                && (cur.code == 95 || cur.code == 96 || cur.code == 99));
        int cloudCount = cover <= 0.08 ? 0 : Math.min(6, Math.max(1, (int) Math.round(cover * 6.0)));
        double cloudOpacity = cover <= 0.08 ? 0.0 : round2(0.28 + cover * 0.62);

        PrecipKind precipKind = PrecipKind.NONE;
        if ("drizzle".equals(icon)) precipKind = PrecipKind.DRIZZLE;
        else if ("rain".equals(icon) || "storm".equals(icon)) precipKind = PrecipKind.RAIN;
        else if ("sleet".equals(icon)) precipKind = PrecipKind.SLEET;
        else if ("snow".equals(icon)) precipKind = PrecipKind.SNOW;
        else if (cur != null && cur.precip != null && cur.precip > 0.0) precipKind = PrecipKind.RAIN;

        double precipAmount = 0.0;
        if (cur != null && cur.precip != null) precipAmount = cur.precip;
        else if (forecast != null && !forecast.hourly.isEmpty() && forecast.hourly.get(0).precip != null) {
            precipAmount = forecast.hourly.get(0).precip;
        }
        boolean metric = forecast != null && "metric".equals(forecast.unitSystem);
        double precipNorm = metric ? precipAmount / 6.0 : precipAmount / 0.25;
        double precipIntensity = 0.0;
        if (precipKind == PrecipKind.DRIZZLE) precipIntensity = clamp01(Math.max(0.28, precipNorm));
        else if (precipKind == PrecipKind.RAIN) precipIntensity = clamp01(Math.max(stormy ? 0.78 : 0.45, precipNorm));
        else if (precipKind == PrecipKind.SLEET) precipIntensity = clamp01(Math.max(0.5, precipNorm));
        else if (precipKind == PrecipKind.SNOW) precipIntensity = clamp01(Math.max(0.45, precipNorm));

        boolean fogActive = "fog".equals(icon) || (cur != null && cur.visibility != null && cur.visibility < 2000.0);
        double fogOpacity = !fogActive ? 0.0
                : ("fog".equals(icon) ? 0.75
                : clamp01(1.0 - (cur.visibility != null ? cur.visibility : 1000.0) / 2000.0) * 0.75 + 0.15);

        boolean starsVisible = (phase == Phase.NIGHT
                || ((phase == Phase.DAWN || phase == Phase.DUSK) && twilightWeight < 0.65))
                && cover < 0.75 && !stormy && !fogActive;
        double starDarkness = phase == Phase.NIGHT ? 1.0 : clamp01(1.0 - twilightWeight * 1.4);
        double starsOpacity = starsVisible ? round2(starDarkness * clamp01(1.0 - cover * 1.1)) : 0.0;

        return new WeatherScene(
                phase,
                round2(twilightWeight),
                paletteFor(phase, icon, fogActive),
                isDayBySun ? CelestialBody.SUN : CelestialBody.MOON,
                Math.round(arcPosition * 1000.0) / 1000.0,
                moonPhase,
                moonIllum,
                starsVisible,
                starsOpacity,
                round2(cover),
                cloudCount,
                cloudOpacity,
                stormy,
                precipKind,
                round2(precipIntensity),
                stormy,
                stormy ? 0.85 : 0.0,
                fogActive,
                round2(fogOpacity)
        );
    }

    public static Palette paletteFor(Phase phase, String icon, boolean fogActive) {
        if ("storm".equals(icon)) {
            return new Palette(0xFF0B1020, 0xFF1E1B3A, 0xFF0F172A, 0xFF4C1D95);
        }
        if ("rain".equals(icon) || "drizzle".equals(icon) || "sleet".equals(icon)) {
            return phase == Phase.NIGHT
                    ? new Palette(0xFF080E1A, 0xFF132033, 0xFF0C1624, 0xFF1E3A5F)
                    : new Palette(0xFF1A293D, 0xFF233C54, 0xFF152436, 0xFF385E7A);
        }
        if ("snow".equals(icon)) {
            return phase == Phase.NIGHT
                    ? new Palette(0xFF0A111F, 0xFF18283B, 0xFF111D2B, 0xFF294861)
                    : new Palette(0xFF24364A, 0xFF385169, 0xFF1E3040, 0xFF6B8FA8);
        }
        if (fogActive || "cloudy".equals(icon)) {
            return phase == Phase.NIGHT
                    ? new Palette(0xFF0C111B, 0xFF18202C, 0xFF101620, 0xFF2B3648)
                    : new Palette(0xFF25303D, 0xFF3A4857, 0xFF232C38, 0xFF64748B);
        }
        if (phase == Phase.DAWN) {
            return new Palette(0xFF161B3A, 0xFF4C2C4D, 0xFF7C3F38, 0xFFF59E0B);
        }
        if (phase == Phase.DUSK) {
            return new Palette(0xFF111633, 0xFF45274A, 0xFF6E323C, 0xFFFB923C);
        }
        if (phase == Phase.NIGHT) {
            return new Palette(0xFF060A17, 0xFF0F1833, 0xFF162344, 0xFF1E3A8A);
        }
        return new Palette(0xFF0C3B66, 0xFF15548A, 0xFF1E6AA3, 0xFF38BDF8);
    }

    private static double defaultCloudCover(String icon) {
        switch (icon == null ? "" : icon) {
            case "clear": return 0.05;
            case "partly_cloudy": return 0.45;
            case "fog": return 0.7;
            case "storm": return 0.95;
            case "cloudy":
            case "drizzle":
            case "rain":
            case "sleet":
            case "snow":
            default: return 0.85;
        }
    }

    private static double clamp01(double v) {
        if (Double.isNaN(v) || Double.isInfinite(v)) return 0.0;
        return Math.max(0.0, Math.min(1.0, v));
    }

    private static double round2(double v) {
        return Math.round(v * 100.0) / 100.0;
    }
}
