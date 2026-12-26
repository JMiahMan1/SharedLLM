package com.jarvisos.app;

import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;

import org.junit.Test;

/** Desktop-JVM tests for the shortcut allow-list. */
public class ShortcutPathsTest {

    @Test
    public void acceptsChatsGamesAndMusicOnly() {
        assertTrue(ShortcutPaths.validPath("/family?chat=room-sam"));
        assertTrue(ShortcutPaths.validPath("/family?tab=games&play=family-cloud-hop"));
        assertTrue(ShortcutPaths.validPath("/media"));
        assertTrue(ShortcutPaths.validPath("/beloved"));

        assertFalse(ShortcutPaths.validPath("/family?tab=games"));
        assertFalse(ShortcutPaths.validPath("/family?tab=games&play="));
        assertFalse(ShortcutPaths.validPath("/family?tab=games&play=family-cloud-hop&room=DOVE"));
        assertFalse(ShortcutPaths.validPath("/family?tab=games&play=../admin"));
        assertFalse(ShortcutPaths.validPath("/media?autoplay=1"));
        assertFalse(ShortcutPaths.validPath("/beloved/export"));
        assertFalse(ShortcutPaths.validPath("/settings"));
        assertFalse(ShortcutPaths.validPath(null));
    }

    @Test
    public void acceptsOnlyKnownShortcutIds() {
        assertTrue(ShortcutPaths.validId("chat:room-sam"));
        assertTrue(ShortcutPaths.validId("chat:room-sam:beloved"));
        assertTrue(ShortcutPaths.validId("game:family-cloud-hop"));
        assertTrue(ShortcutPaths.validId("media:music"));

        assertFalse(ShortcutPaths.validId("chat:"));
        assertFalse(ShortcutPaths.validId("game:"));
        assertFalse(ShortcutPaths.validId("media:"));
        assertFalse(ShortcutPaths.validId("other:thing"));
        assertFalse(ShortcutPaths.validId(null));
    }

    @Test
    public void chatHelpersStayChatOnly() {
        assertTrue(ShortcutPaths.validChatPath("/family?chat=room-sam"));
        assertFalse(ShortcutPaths.validChatPath("/family?tab=games&play=family-cloud-hop"));
        assertTrue(ShortcutPaths.validChatId("chat:room-sam"));
        assertFalse(ShortcutPaths.validChatId("game:family-cloud-hop"));
    }
}
