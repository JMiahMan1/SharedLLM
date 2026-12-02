package com.jarvisos.app;

import android.graphics.Bitmap;
import android.graphics.BitmapShader;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.LinearGradient;
import android.graphics.Paint;
import android.graphics.Rect;
import android.graphics.Shader;
import android.graphics.Typeface;

/** Emoji or initials on a game gradient, filling the launcher's visible zone. */
public final class GameIconArt {
    /**
     * How much of the adaptive icon's visible zone the glyph fills. The
     * launcher shows the middle 72 of the icon's 108 and masks the rest, so
     * the glyph is drawn at about 92% of that zone: as large as the mask
     * shows without touching its edge.
     */
    static final float GLYPH_FILL = 0.92f;

    private GameIconArt() {}

    static boolean hasEmoji(String value) {
        return value != null && !value.trim().isEmpty();
    }

    static String artText(String emoji, String monogram, String label) {
        if (hasEmoji(emoji)) return emoji.trim();
        return monogramFor(monogram, label);
    }

    public static String monogramFor(String monogram, String label) {
        String m = monogram == null ? "" : monogram.trim();
        if (!m.isEmpty()) return m;
        String l = label == null ? "" : label.trim();
        if (l.isEmpty()) return "?";
        String[] words = l.split("\\s+");
        if (words.length >= 2 && !words[0].isEmpty() && !words[1].isEmpty()) {
            return (words[0].substring(0, 1) + words[1].substring(0, 1)).toUpperCase();
        }
        return l.substring(0, Math.min(2, l.length())).toUpperCase();
    }

    public static int safeSize(int iconSize) {
        return iconSize * 2 / 3;
    }

    /** A darker end colour when a game has only one API colour. */
    public static int gradientEnd(int colour) {
        int r = Math.round(((colour >> 16) & 0xff) * 0.68f);
        int g = Math.round(((colour >> 8) & 0xff) * 0.68f);
        int b = Math.round((colour & 0xff) * 0.68f);
        return 0xff000000 | (r << 16) | (g << 8) | b;
    }

    /** Text width at one size, so the fill maths can be measured without a canvas. */
    interface TextWidth {
        float widthAt(float textSize);
    }

    /** Text ink height at one size. */
    interface TextHeight {
        float heightAt(float textSize);
    }

    /**
     * The size at which the glyph fills the visible zone: as wide as
     * {@code visible * GLYPH_FILL}, and never taller than that. Text width
     * scales with the size, so a few passes settle on the fit.
     */
    static float fillTextSize(float visible, TextWidth width, TextHeight height) {
        float target = visible * GLYPH_FILL;
        float size = target;
        for (int i = 0; i < 6; i++) {
            float measured = width.widthAt(size);
            if (measured <= 0f) return visible * 0.66f;
            float next = size * target / measured;
            boolean settled = Math.abs(next - size) < 0.5f;
            size = next;
            if (settled) break;
        }
        float ink = height.heightAt(size);
        if (ink > target) size *= target / ink;
        return size;
    }

    public static Bitmap bitmap(int iconSize, int visibleSize, int colour, int colourTo,
                                String emoji, String monogram, String label) {
        Bitmap bitmap = Bitmap.createBitmap(iconSize, iconSize, Bitmap.Config.ARGB_8888);
        Canvas canvas = new Canvas(bitmap);
        Paint background = new Paint(Paint.ANTI_ALIAS_FLAG);
        background.setShader(new LinearGradient(0, 0, iconSize, iconSize,
            colour, colourTo, Shader.TileMode.CLAMP));
        // The gradient is full bleed; the launcher masks the edges it hides.
        canvas.drawRect(0, 0, iconSize, iconSize, background);

        drawText(canvas, iconSize, Math.min(visibleSize, safeSize(iconSize)),
            emoji, monogram, label);
        return bitmap;
    }

    /**
     * Draw the emoji or monogram centred and filling the visible zone. The
     * launcher draws the small Jarvis badge at the bottom right of a pinned
     * shortcut itself, so no badge is drawn here: it would show twice.
     */
    static void drawText(Canvas canvas, int iconSize, int visibleSize,
                         String emoji, String monogram, String label) {
        String text = artText(emoji, monogram, label);
        Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG | Paint.SUBPIXEL_TEXT_FLAG);
        paint.setColor(Color.WHITE);
        paint.setTypeface(Typeface.create(Typeface.DEFAULT, Typeface.BOLD));
        paint.setShadowLayer(Math.max(1f, visibleSize * 0.025f), 0, visibleSize * 0.015f, 0x55000000);

        float size = fillTextSize(visibleSize,
            textSize -> widthAt(paint, text, textSize),
            textSize -> heightAt(paint, text, textSize));
        paint.setTextSize(size);

        Rect ink = new Rect();
        paint.getTextBounds(text, 0, text.length(), ink);
        float x;
        float baseline;
        if (ink.isEmpty()) {
            x = iconSize / 2f - paint.measureText(text) / 2f;
            Paint.FontMetrics metrics = paint.getFontMetrics();
            baseline = iconSize / 2f - (metrics.ascent + metrics.descent) / 2f;
        } else {
            // Centre the ink, not the font box: emoji sit high above the baseline.
            x = iconSize / 2f - (ink.left + ink.right) / 2f;
            baseline = iconSize / 2f - (ink.top + ink.bottom) / 2f;
        }
        canvas.drawText(text, x, baseline, paint);
    }

    private static float widthAt(Paint paint, String text, float textSize) {
        paint.setTextSize(textSize);
        return paint.measureText(text);
    }

    private static float heightAt(Paint paint, String text, float textSize) {
        paint.setTextSize(textSize);
        Rect bounds = new Rect();
        paint.getTextBounds(text, 0, text.length(), bounds);
        return bounds.height();
    }

    /** Crop away the adaptive margin for an in-app picker row. */
    public static Bitmap roundIcon(int size, int colour, int colourTo,
                                   String emoji, String monogram, String label) {
        int fullSize = size * 3 / 2;
        Bitmap full = bitmap(fullSize, size, colour, colourTo, emoji, monogram, label);
        Bitmap cropped = Bitmap.createBitmap(full, (fullSize - size) / 2, (fullSize - size) / 2, size, size);
        Bitmap round = Bitmap.createBitmap(size, size, Bitmap.Config.ARGB_8888);
        Canvas canvas = new Canvas(round);
        Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG);
        paint.setShader(new BitmapShader(cropped, Shader.TileMode.CLAMP, Shader.TileMode.CLAMP));
        canvas.drawCircle(size / 2f, size / 2f, size / 2f, paint);
        return round;
    }
}
