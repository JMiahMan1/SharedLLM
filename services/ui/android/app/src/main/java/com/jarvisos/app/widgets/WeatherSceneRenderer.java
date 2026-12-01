package com.jarvisos.app.widgets;

import android.graphics.Bitmap;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.LinearGradient;
import android.graphics.Paint;
import android.graphics.Path;
import android.graphics.RadialGradient;
import android.graphics.RectF;
import android.graphics.Shader;

/**
 * Renders a simplified, static layered scene {@link Bitmap} from a {@link WeatherScene}
 * for {@link WeatherWidget} RemoteViews backgrounds. Kept compact (160x112) so
 * multi-size RemoteViews maps stay well below Android's Binder IPC limit while
 * gradients, glow, clouds, and weather effects upscale smoothly.
 */
final class WeatherSceneRenderer {

    private static final int BITMAP_W = 160;
    private static final int BITMAP_H = 112;

    private static final float[][] STAR_COORDS = {
            {0.12f, 0.14f, 1.1f}, {0.26f, 0.22f, 0.8f}, {0.38f, 0.10f, 1.3f},
            {0.52f, 0.18f, 0.9f}, {0.67f, 0.12f, 1.2f}, {0.81f, 0.24f, 1.0f},
            {0.91f, 0.15f, 0.8f}, {0.18f, 0.35f, 0.9f}, {0.44f, 0.31f, 1.1f},
            {0.73f, 0.36f, 0.8f}, {0.86f, 0.41f, 1.0f}, {0.07f, 0.44f, 0.7f}
    };

    private WeatherSceneRenderer() {}

    static Bitmap render(WeatherScene scene) {
        Bitmap bmp = Bitmap.createBitmap(BITMAP_W, BITMAP_H, Bitmap.Config.ARGB_8888);
        Canvas canvas = new Canvas(bmp);
        float w = BITMAP_W;
        float h = BITMAP_H;

        // 1. Sky vertical gradient
        Paint skyPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
        skyPaint.setShader(new LinearGradient(
                0f, 0f, 0f, h,
                new int[]{scene.sky.top, scene.sky.mid, scene.sky.bottom},
                new float[]{0f, 0.55f, 1f},
                Shader.TileMode.CLAMP
        ));
        canvas.drawRect(0f, 0f, w, h, skyPaint);

        // 2. Horizon glow (stronger at dawn/dusk)
        float glowAlpha = (scene.phase == WeatherScene.Phase.DAWN || scene.phase == WeatherScene.Phase.DUSK)
                ? (float) (0.35 + 0.35 * scene.twilightWeight)
                : 0.22f;
        Paint glowPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
        glowPaint.setShader(new RadialGradient(
                w * 0.5f, h * 1.02f, w * 0.72f,
                withAlpha(scene.sky.horizonGlow, glowAlpha),
                0x00000000,
                Shader.TileMode.CLAMP
        ));
        canvas.drawRect(0f, 0f, w, h, glowPaint);

        // 3. Stars on clear/partly-clear nights & twilight
        if (scene.starsVisible && scene.starsOpacity > 0.02) {
            Paint starPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
            starPaint.setColor(withAlpha(0xFFF8FAFC, (float) scene.starsOpacity));
            for (float[] s : STAR_COORDS) {
                canvas.drawCircle(s[0] * w, s[1] * h, s[2], starPaint);
            }
        }

        // 4. Celestial body (sun or moon along upper sky arc)
        drawCelestial(canvas, scene, w, h);

        // 5. Clouds
        if (scene.cloudCount > 0 && scene.cloudOpacity > 0.02) {
            drawClouds(canvas, scene, w, h);
        }

        // 6. Precipitation (rain, drizzle, sleet, snow)
        if (scene.precipKind != WeatherScene.PrecipKind.NONE && scene.precipIntensity > 0.02) {
            drawPrecipitation(canvas, scene, w, h);
        }

        // 7. Thunder lightning accent
        if (scene.thunderActive) {
            drawLightning(canvas, w, h);
        }

        // 8. Fog mist band
        if (scene.fogActive && scene.fogOpacity > 0.02) {
            Paint fogPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
            fogPaint.setShader(new LinearGradient(
                    0f, h * 0.45f, 0f, h,
                    0x00CBD5E1,
                    withAlpha(0xFFCBD5E1, (float) (scene.fogOpacity * 0.45)),
                    Shader.TileMode.CLAMP
            ));
            canvas.drawRect(0f, h * 0.45f, w, h, fogPaint);
        }

        // 9. Gentle readability scrim so widget text always has crisp contrast
        Paint scrimPaint = new Paint();
        scrimPaint.setShader(new LinearGradient(
                0f, 0f, 0f, h,
                0x1A020617,
                0x48020617,
                Shader.TileMode.CLAMP
        ));
        canvas.drawRect(0f, 0f, w, h, scrimPaint);

        return bmp;
    }

    private static void drawCelestial(Canvas canvas, WeatherScene scene, float w, float h) {
        double pos = scene.celestialPosition;
        float cx = (float) (w * (0.18 + pos * 0.64));
        float arc = (float) Math.sin(pos * Math.PI);
        float cy = (float) (h * (0.48 - arc * 0.30));

        if (scene.celestialBody == WeatherScene.CelestialBody.SUN) {
            float radius = 9.5f;
            boolean warm = scene.phase == WeatherScene.Phase.DAWN || scene.phase == WeatherScene.Phase.DUSK;

            int[] bloomColors = warm
                    ? new int[]{0x50FB923C, 0x20F59E0B, 0x08F59E0B, 0x00F59E0B}
                    : new int[]{0x40FDE047, 0x18FEF08A, 0x06FEF08A, 0x00FEF08A};
            Paint bloom = new Paint(Paint.ANTI_ALIAS_FLAG);
            bloom.setShader(new RadialGradient(cx, cy, radius * 4.2f,
                    bloomColors, new float[]{0f, 0.35f, 0.68f, 1f}, Shader.TileMode.CLAMP));
            canvas.drawCircle(cx, cy, radius * 4.2f, bloom);

            int[] discColors = warm
                    ? new int[]{0xFFFFFEF5, 0xFFFFEDD5, 0xFFFB923C, 0x00F97316}
                    : new int[]{0xFFFFFEF5, 0xFFFEF9C3, 0xFFFDE047, 0x00FACC15};
            Paint disc = new Paint(Paint.ANTI_ALIAS_FLAG);
            disc.setShader(new RadialGradient(cx, cy, radius,
                    discColors, new float[]{0f, 0.58f, 0.88f, 1f}, Shader.TileMode.CLAMP));
            canvas.drawCircle(cx, cy, radius, disc);
        } else {
            float radius = 8.5f;
            Paint halo = new Paint(Paint.ANTI_ALIAS_FLAG);
            halo.setShader(new RadialGradient(cx, cy, radius * 2.6f,
                    new int[]{0x38E2E8F0, 0x14C7D2FE, 0x00E2E8F0},
                    new float[]{0f, 0.55f, 1f},
                    Shader.TileMode.CLAMP));
            canvas.drawCircle(cx, cy, radius * 2.6f, halo);

            Paint lit = new Paint(Paint.ANTI_ALIAS_FLAG);
            lit.setColor(0xFFF1F5F9);
            int phaseIdx = WeatherWidgetTiers.moonPhaseIndex(scene.moonPhase);
            if (phaseIdx == 4) {
                canvas.drawCircle(cx, cy, radius, lit);
            } else if (phaseIdx == 0) {
                lit.setStyle(Paint.Style.STROKE);
                lit.setStrokeWidth(1.2f);
                lit.setColor(0x66E2E8F0);
                canvas.drawCircle(cx, cy, radius, lit);
            } else {
                // Dark base + lit crescent/quarter/gibbous
                Paint dark = new Paint(Paint.ANTI_ALIAS_FLAG);
                dark.setColor(0x330F172A);
                canvas.drawCircle(cx, cy, radius, dark);

                RectF oval = new RectF(cx - radius, cy - radius, cx + radius, cy + radius);
                boolean waxing = phaseIdx < 4;
                canvas.save();
                Path clip = new Path();
                clip.addCircle(cx, cy, radius, Path.Direction.CW);
                canvas.clipPath(clip);
                canvas.drawArc(oval, waxing ? -90f : 90f, 180f, true, lit);
                if (phaseIdx == 3 || phaseIdx == 5) {
                    RectF inner = new RectF(cx - radius * 0.45f, cy - radius, cx + radius * 0.45f, cy + radius);
                    canvas.drawOval(inner, lit);
                } else if (phaseIdx == 1 || phaseIdx == 7) {
                    RectF cut = new RectF(cx - radius * 0.52f, cy - radius, cx + radius * 0.52f, cy + radius);
                    Paint mask = new Paint(Paint.ANTI_ALIAS_FLAG);
                    mask.setColor(scene.sky.mid);
                    canvas.drawOval(cut, mask);
                }
                canvas.restore();
            }
        }
    }

    private static void drawClouds(Canvas canvas, WeatherScene scene, float w, float h) {
        int baseColor = scene.stormy ? 0xFF334155 : 0xFFE2E8F0;
        Paint p = new Paint(Paint.ANTI_ALIAS_FLAG);
        float alpha = (float) (scene.cloudOpacity * (scene.stormy ? 0.45 : 0.24));
        p.setColor(withAlpha(baseColor, alpha));

        float[][] puffs = {
                {0.18f, 0.26f, 22f, 10f},
                {0.48f, 0.20f, 28f, 12f},
                {0.78f, 0.30f, 24f, 11f},
                {0.32f, 0.36f, 25f, 10f},
                {0.65f, 0.40f, 22f, 9f},
                {0.88f, 0.18f, 18f, 8f}
        };
        int count = Math.min(puffs.length, scene.cloudCount);
        for (int i = 0; i < count; i++) {
            float cx = puffs[i][0] * w;
            float cy = puffs[i][1] * h;
            float rx = puffs[i][2];
            float ry = puffs[i][3];
            canvas.drawOval(new RectF(cx - rx, cy - ry, cx + rx, cy + ry), p);
            canvas.drawCircle(cx - rx * 0.35f, cy - ry * 0.45f, ry * 0.85f, p);
            canvas.drawCircle(cx + rx * 0.25f, cy - ry * 0.55f, ry * 0.95f, p);
        }
    }

    private static void drawPrecipitation(Canvas canvas, WeatherScene scene, float w, float h) {
        Paint p = new Paint(Paint.ANTI_ALIAS_FLAG);
        float alpha = (float) (0.22 + 0.32 * scene.precipIntensity);
        if (scene.precipKind == WeatherScene.PrecipKind.SNOW) {
            p.setColor(withAlpha(0xFFF8FAFC, alpha));
            for (int i = 0; i < 18; i++) {
                float x = ((i * 29 + 11) % 154) + 3f;
                float y = ((i * 37 + 17) % 98) + 8f;
                canvas.drawCircle(x, y, (i % 2 == 0) ? 1.4f : 1.0f, p);
            }
        } else {
            p.setColor(withAlpha(0xFF93C5FD, alpha));
            p.setStrokeWidth(scene.precipKind == WeatherScene.PrecipKind.DRIZZLE ? 0.9f : 1.2f);
            p.setStrokeCap(Paint.Cap.ROUND);
            int streaks = scene.precipKind == WeatherScene.PrecipKind.DRIZZLE ? 12 : 18;
            for (int i = 0; i < streaks; i++) {
                float x = ((i * 23 + 7) % 150) + 5f;
                float y = ((i * 31 + 13) % 86) + 12f;
                float len = scene.precipKind == WeatherScene.PrecipKind.DRIZZLE ? 5f : 8f;
                canvas.drawLine(x, y, x - 2.2f, y + len, p);
            }
        }
    }

    private static void drawLightning(Canvas canvas, float w, float h) {
        Paint bolt = new Paint(Paint.ANTI_ALIAS_FLAG);
        bolt.setColor(0x88DDD6FE);
        bolt.setStyle(Paint.Style.STROKE);
        bolt.setStrokeWidth(1.6f);
        bolt.setStrokeJoin(Paint.Join.ROUND);
        Path path = new Path();
        path.moveTo(w * 0.72f, h * 0.22f);
        path.lineTo(w * 0.67f, h * 0.36f);
        path.lineTo(w * 0.73f, h * 0.36f);
        path.lineTo(w * 0.68f, h * 0.52f);
        canvas.drawPath(path, bolt);
    }

    private static int withAlpha(int argb, float alpha01) {
        int a = Math.max(0, Math.min(255, Math.round(alpha01 * 255f)));
        return (a << 24) | (argb & 0x00FFFFFF);
    }
}
