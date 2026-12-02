package com.jarvisos.app;

import android.graphics.Bitmap;
import android.graphics.BitmapShader;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.LinearGradient;
import android.graphics.Paint;
import android.graphics.Shader;
import android.graphics.Typeface;

/** Emoji or initials on a game gradient, inside the adaptive icon safe zone. */
public final class GameIconArt {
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

    /**
     * Draw the game's emoji (or monogram) centred on the icon. The emoji is
     * scaled so it stays within the safe zone - the middle 66% of the canvas
     * that every launcher shows - while the monogram keeps the classic size.
     */
    public static void drawText(Canvas canvas, String emoji, String monogram, String label, int iconPx, int safePx) {
        String text = artText(emoji, monogram, label);
        Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG);
        paint.setColor(Color.WHITE);
        paint.setTypeface(Typeface.create(Typeface.DEFAULT, Typeface.BOLD));
        paint.setTextAlign(Paint.Align.CENTER);
        if (hasEmoji(emoji)) {
            // Measure at the safe size, then shrink so the emoji never leaves the safe zone.
            paint.setTextSize(safePx);
            float width = paint.measureText(text);
            if (width > safePx) paint.setTextSize(safePx * safePx / width);
        } else {
            paint.setTextSize(safePx * 0.42f);
        }
        Paint.FontMetrics fm = paint.getFontMetrics();
        float y = iconPx / 2f - (fm.ascent + fm.descent) / 2f;
        canvas.drawText(text, iconPx / 2f, y, paint);
    }

    public static Bitmap bitmap(int iconSize, int visibleSize, int colour, int colourTo,
                                String emoji, String monogram, String label) {
        Bitmap bitmap = Bitmap.createBitmap(iconSize, iconSize, Bitmap.Config.ARGB_8888);
        Canvas canvas = new Canvas(bitmap);
        Paint background = new Paint(Paint.ANTI_ALIAS_FLAG);
        background.setShader(new LinearGradient(0, 0, iconSize, iconSize,
            colour, colourTo, Shader.TileMode.CLAMP));
        canvas.drawRect(0, 0, iconSize, iconSize, background);

        String text = artText(emoji, monogram, label);
        float safe = Math.min(visibleSize, safeSize(iconSize));
        Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG | Paint.SUBPIXEL_TEXT_FLAG);
        paint.setColor(0xffffffff);
        paint.setTextAlign(Paint.Align.CENTER);
        paint.setShadowLayer(Math.max(1f, safe * 0.025f), 0, safe * 0.015f, 0x55000000);
        float textSize = safe * 0.66f;
        paint.setTextSize(textSize);
        float maxWidth = safe * 0.82f;
        while (textSize > 12f && paint.measureText(text) > maxWidth) {
            textSize -= 2f;
            paint.setTextSize(textSize);
        }
        Paint.FontMetrics metrics = paint.getFontMetrics();
        float baseline = iconSize / 2f - (metrics.ascent + metrics.descent) / 2f;
        canvas.drawText(text, iconSize / 2f, baseline, paint);
        return bitmap;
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
