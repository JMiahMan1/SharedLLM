package com.jarvisos.app;

import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.Paint;
import android.graphics.Typeface;

/**
 * The art on a pinned game icon: the game's own emoji centred on its colour,
 * falling back to the two-letter monogram when the game has no emoji.
 *
 * <p>Whether the emoji is used is pure logic and unit-tested here; only the
 * drawing itself needs an Android {@link Canvas}.
 */
public final class GameIconArt {

    private GameIconArt() {
    }

    /** Whether the request carries an emoji worth drawing on the icon. */
    public static boolean hasEmoji(String emoji) {
        return emoji != null && !emoji.trim().isEmpty();
    }

    /** The text to draw on the colour: the emoji when present, else the monogram. */
    public static String artText(String emoji, String monogram, String label) {
        if (hasEmoji(emoji)) return emoji.trim();
        return monogramFor(monogram, label);
    }

    /** One or two letters for the monogram: the web app's, else the name's first letters. */
    public static String monogramFor(String monogram, String label) {
        String m = monogram == null ? "" : monogram.trim();
        if (m.isEmpty()) {
            String[] parts = label.trim().split("\\s+");
            if (parts.length == 0 || parts[0].isEmpty()) return "?";
            m = parts.length == 1
                    ? parts[0].substring(0, Math.min(2, parts[0].length()))
                    : parts[0].substring(0, 1) + parts[parts.length - 1].substring(0, 1);
        }
        return m.substring(0, Math.min(2, m.length())).toUpperCase();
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
}
