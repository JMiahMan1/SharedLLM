package com.jarvisos.app;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;

import org.junit.Test;

/** Desktop-JVM tests for the game shortcut's id, name and deep link. */
public class GameShortcutIntentTest {

    @Test
    public void idMatchesTheWebPlugin() {
        assertEquals("game:family-cloud-hop", GameShortcutIntent.id("family-cloud-hop"));
        assertEquals("game:family-cloud-hop", GameShortcutIntent.id(" family-cloud-hop "));
    }

    @Test
    public void pathOpensExactlyThatGame() {
        assertEquals("/family?tab=games&play=family-cloud-hop",
            GameShortcutIntent.path("family-cloud-hop"));
        assertEquals("/family?tab=games&play=my%20game", GameShortcutIntent.path("my game"));
    }

    @Test
    public void labelIsTheTitleOrTheSlug() {
        assertEquals("Cloud Hop", GameShortcutIntent.label(" Cloud Hop ", "family-cloud-hop"));
        assertEquals("family-cloud-hop", GameShortcutIntent.label(null, "family-cloud-hop"));
        assertEquals("family-cloud-hop", GameShortcutIntent.label("   ", "family-cloud-hop"));
    }

    @Test
    public void onlyLauncherSafeSlugsMakeAShortcut() {
        assertTrue(GameShortcutIntent.valid("family-cloud-hop"));
        assertTrue(GameShortcutIntent.valid("abc.def_1~2-3"));
        assertFalse(GameShortcutIntent.valid(""));
        assertFalse(GameShortcutIntent.valid("   "));
        assertFalse(GameShortcutIntent.valid(null));
        assertFalse(GameShortcutIntent.valid("my game"));
        assertFalse(GameShortcutIntent.valid("../settings"));
    }
}
