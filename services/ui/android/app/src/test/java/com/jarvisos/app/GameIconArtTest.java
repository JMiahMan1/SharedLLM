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
    public void monogramFallsBackToLabelInitials() {
        assertEquals("CH", GameIconArt.monogramFor("", "Cloud Hop"));
        assertEquals("CH", GameIconArt.monogramFor(null, "Cloud Hop"));
        assertEquals("CL", GameIconArt.monogramFor("", "Cloud"));
        assertEquals("M", GameIconArt.monogramFor("M", "Music"));
        assertEquals("?", GameIconArt.monogramFor("", ""));
    }
}
