package com.jarvisos.app;

import static org.junit.Assert.assertTrue;

import android.graphics.Bitmap;
import android.graphics.Color;

import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.annotation.GraphicsMode;

/**
 * Draws real pixels, so the icon can be measured the way the launcher shows
 * it: the gradient reaching every corner and the glyph filling the visible
 * middle 72 of the adaptive icon's 108.
 */
@RunWith(RobolectricTestRunner.class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
public class GameIconArtRenderTest {
    private static final int ICON = 432;
    private static final int VISIBLE = 288;
    private static final int INSET = (ICON - VISIBLE) / 2;
    private static final int FROM = 0xFF123A4C;
    private static final int TO = 0xFF0C2734;

    @Test
    public void theGradientCoversTheWholeCanvas() {
        Bitmap art = icon("", "CH", "Cloud Hop");

        assertNear(FROM, art.getPixel(0, 0));
        assertNear(TO, art.getPixel(ICON - 1, ICON - 1));
    }

    @Test
    public void anEmojiFillsTheVisibleZone() {
        assertFills(icon("\u2600", "", "Sunny"));
    }

    @Test
    public void aMonogramFillsTheVisibleZone() {
        assertFills(icon("", "CH", "Cloud Hop"));
    }

    private static Bitmap icon(String emoji, String monogram, String label) {
        return GameIconArt.bitmap(ICON, VISIBLE, FROM, TO, emoji, monogram, label);
    }

    /** The glyph's ink, found as the pixels the gradient alone cannot explain. */
    private static void assertFills(Bitmap art) {
        int left = ICON;
        int top = ICON;
        int right = -1;
        int bottom = -1;
        for (int y = 0; y < ICON; y++) {
            for (int x = 0; x < ICON; x++) {
                if (!differsFromGradient(art.getPixel(x, y), x, y)) continue;
                left = Math.min(left, x);
                top = Math.min(top, y);
                right = Math.max(right, x);
                bottom = Math.max(bottom, y);
            }
        }
        assertTrue("nothing was drawn", right > left);
        float width = right - left + 1;
        assertTrue("the glyph is only " + width + " of " + VISIBLE,
            width >= VISIBLE * 0.85f);
        assertTrue("the glyph leaves the visible zone: " + left + ".." + right,
            left >= INSET && right < INSET + VISIBLE);
        assertTrue("the glyph leaves the visible zone: " + top + ".." + bottom,
            top >= INSET && bottom < INSET + VISIBLE);
    }

    /**
     * The glyph and its drop shadow differ from the gradient. The shadow is
     * dark enough (below the threshold) to stay out of the measured ink.
     */
    private static boolean differsFromGradient(int pixel, int x, int y) {
        float along = Math.min(1f, (x + y) / (2f * (ICON - 1)));
        int expected = blend(FROM, TO, along);
        return Math.abs(Color.red(pixel) - Color.red(expected)) > 40
            || Math.abs(Color.green(pixel) - Color.green(expected)) > 40
            || Math.abs(Color.blue(pixel) - Color.blue(expected)) > 40;
    }

    private static int blend(int from, int to, float along) {
        return Color.rgb(
            Math.round(Color.red(from) + (Color.red(to) - Color.red(from)) * along),
            Math.round(Color.green(from) + (Color.green(to) - Color.green(from)) * along),
            Math.round(Color.blue(from) + (Color.blue(to) - Color.blue(from)) * along));
    }

    private static void assertNear(int expected, int actual) {
        int difference = Math.max(
            Math.abs(Color.red(expected) - Color.red(actual)),
            Math.max(Math.abs(Color.green(expected) - Color.green(actual)),
                Math.abs(Color.blue(expected) - Color.blue(actual))));
        assertTrue("painted " + Integer.toHexString(actual)
            + ", expected about " + Integer.toHexString(expected), difference <= 3);
    }
}
