package com.jarvisos.app;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertNull;
import static org.junit.Assert.assertTrue;

import org.json.JSONObject;
import org.junit.Test;

import java.nio.file.Files;
import java.nio.file.Path;

/**
 * JVM unit tests for the standalone Bible Android flavor and push-notification
 * flavor scoping (the Bible icon must show only Bible badge counts).
 *
 * {@link DeviceInfoPlugin#companionPackageForFlavor} and
 * {@link NotificationFlavorFilter} are free of Android imports, so these run on
 * the local JVM (./gradlew testFullDebugUnitTest / testBibleDebugUnitTest).
 */
public class BibleFlavorAndPushTest {

    @Test
    public void flavorsJsonRegistersBibleWithSuffixAndRoute() throws Exception {
        // Unit tests run from services/ui/android/app/; the registry lives one level up.
        Path registry = Path.of("flavors.json");
        if (!Files.isReadable(registry)) registry = Path.of("../flavors.json");
        JSONObject root = new JSONObject(new String(Files.readAllBytes(registry)));
        JSONObject flavors = root.getJSONObject("flavors");
        JSONObject bible = flavors.getJSONObject("bible");
        assertEquals(".bible", bible.getString("applicationIdSuffix"));
        assertEquals("/bible", bible.getString("route"));
        assertEquals("Jarvis Bible", bible.getString("displayName"));
        assertEquals("#5B21B6", bible.getString("launcherBackground"));
    }

    @Test
    public void deviceInfoPluginMapsBibleToCompanionPackage() {
        assertEquals("com.jarvisos.app.bible", DeviceInfoPlugin.companionPackageForFlavor("bible"));
        assertEquals("com.jarvisos.app.beloved", DeviceInfoPlugin.companionPackageForFlavor("beloved"));
        assertEquals("com.jarvisos.app.family", DeviceInfoPlugin.companionPackageForFlavor("family"));
        assertNull(DeviceInfoPlugin.companionPackageForFlavor("unknown"));
    }

    @Test
    public void bibleFlavorPostsOnlyBibleNotifications() {
        // Bible category and any /bible path are allowed on the Bible flavor.
        assertTrue(NotificationFlavorFilter.shouldPost("bible", "bible", "/bible", false));
        assertTrue(NotificationFlavorFilter.shouldPost("bible", "bible", "/bible/plan/1", false));
        assertTrue(NotificationFlavorFilter.shouldPost("bible", "bible", "/bible?tab=read", false));
        // Non-Bible notifications are dropped before posting on the Bible flavor.
        assertFalse(NotificationFlavorFilter.shouldPost("bible", "chat", "/family", false));
        assertFalse(NotificationFlavorFilter.shouldPost("bible", "admin", "/admin", false));
        assertFalse(NotificationFlavorFilter.shouldPost("bible", "guardian", "/guardian", false));
        assertFalse(NotificationFlavorFilter.shouldPost("bible", "home", "/home", false));
        assertFalse(NotificationFlavorFilter.shouldPost("bible", "mail", "/mail", false));
        assertFalse(NotificationFlavorFilter.shouldPost("bible", "", "/cameras", false));
    }

    @Test
    public void fullFlavorPostsBibleOnlyWhenCompanionAbsent() {
        // Companion not installed: full app keeps posting Bible notifications.
        assertTrue(NotificationFlavorFilter.shouldPost("full", "bible", "/bible", false));
        assertTrue(NotificationFlavorFilter.shouldPost("full", "bible", "/bible?tab=progress", false));
        // Companion installed: full app skips Bible (the Bible app owns them).
        assertFalse(NotificationFlavorFilter.shouldPost("full", "bible", "/bible", true));
        assertFalse(NotificationFlavorFilter.shouldPost("full", "bible", "/bible/plan/1", true));
        // Non-Bible notifications are unaffected by the companion.
        assertTrue(NotificationFlavorFilter.shouldPost("full", "chat", "/family", true));
        assertTrue(NotificationFlavorFilter.shouldPost("full", "admin", "/admin", true));
        assertTrue(NotificationFlavorFilter.shouldPost("full", "guardian", "/guardian/apps", true));
        assertTrue(NotificationFlavorFilter.shouldPost("full", "home", "/home", true));
        assertTrue(NotificationFlavorFilter.shouldPost("full", "mail", "/mail", true));
    }
}
