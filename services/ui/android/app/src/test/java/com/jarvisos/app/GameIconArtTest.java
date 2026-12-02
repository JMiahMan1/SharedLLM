package com.jarvisos.app;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;

import org.junit.Test;

/** Desktop-JVM tests for the art drawn on a pinned game icon. */
public class GameIconArtTest {

    @Test
    public void emojiPresentDrawsEmoji() {
        assertTrue(GameIconArt.hasEmoji("\u2601\ufe0f"));
        assertEquals("\u2601\ufe0f", GameIconArt.artText("\u2601\ufe0f", "CH", "Cloud Hop"));
    }

    @Test
    public void blankEmojiFallsBackToMonogram() {
        assertFalse(GameIconArt.hasEmoji(null));
        assertFalse(GameIconArt.hasEmoji(""));
        assertFalse(GameIconArt.hasEmoji("   "));
        assertEquals("CH", GameIconArt.artText(null, "CH", "Cloud Hop"));
        assertEquals("CH", GameIconArt.artText("   ", "CH", "Cloud Hop"));
    }

    @Test
    public void emojiIsTrimmed() {
        assertEquals("\u2601\ufe0f", GameIconArt.artText(" \u2601\ufe0f ", "CH", "Cloud Hop"));
    }

    @Test
    public void adaptiveArtUsesTheTwoThirdsSafeZone() {
        assertEquals(288, GameIconArt.safeSize(432));
        assertEquals(128, GameIconArt.safeSize(192));
    }

    @Test
    public void missingGradientEndUsesADarkerShade() {
        assertEquals(0xff0c2734, GameIconArt.gradientEnd(0xff123a4c));
    }

    @Test
    public void anEmojiFillsTheVisibleZone() {
        float visible = 288f;
        // A square emoji: its advance is about one text size.
        float size = GameIconArt.fillTextSize(visible, s -> s, s -> s);
        float width = size;
        assertTrue("the emoji is " + width + " of " + visible, width >= visible * 0.85f);
        assertTrue("the emoji leaves the visible zone", width <= visible);
        assertTrue(size <= visible);
    }

    @Test
    public void aMonogramFillsTheVisibleZone() {
        float visible = 288f;
        // Two bold capitals advance about 0.7 text sizes each.
        float size = GameIconArt.fillTextSize(visible, s -> s * 1.4f, s -> s * 0.72f);
        float width = size * 1.4f;
        assertTrue("the monogram is " + width + " of " + visible, width >= visible * 0.85f);
        assertTrue("the monogram leaves the visible zone", width <= visible);
        assertTrue(size * 0.72f <= visible);
    }

    @Test
    public void aTallGlyphStaysInsideTheVisibleZone() {
        float visible = 288f;
        // Wider than the zone by height only: the height, not the width, decides.
        float size = GameIconArt.fillTextSize(visible, s -> s, s -> s * 1.4f);
        assertTrue(size * 1.4f <= visible * GameIconArt.GLYPH_FILL + 0.5f);
    }

    @Test
    public void monogramFallsBackToLabelInitials() {
        assertEquals("CH", GameIconArt.monogramFor("", "Cloud Hop"));
        assertEquals("CH", GameIconArt.monogramFor(null, "Cloud Hop"));
        assertEquals("CL", GameIconArt.monogramFor("", "Cloud"));
        assertEquals("M", GameIconArt.monogramFor("M", "Music"));
        assertEquals("?", GameIconArt.monogramFor("", ""));
    }
}
