package com.jarvisos.app;

/**
 * Pure decision: should this notification be posted by the running app flavor?
 *
 * <p>Free of Android imports so the rules run in plain JVM tests. The caller
 * supplies the running flavor and whether the Bible companion package is
 * installed; this class only applies the scoping rules.
 */
final class NotificationFlavorFilter {

    static final String FLAVOR_BIBLE = "bible";
    static final String FLAVOR_FULL = "full";
    static final String BIBLE_COMPANION_PACKAGE = "com.jarvisos.app.bible";

    private NotificationFlavorFilter() {}

    /**
     * True when a notification with this category/path belongs to the Bible app.
     * A Bible notification is the "bible" category or a link/path under /bible.
     */
    static boolean isBibleNotification(String category, String path) {
        if ("bible".equals(category)) return true;
        if (path == null) return false;
        return path.equals("/bible") || path.startsWith("/bible/") || path.startsWith("/bible?");
    }

    /**
     * Whether the running flavor should post this notification.
     *
     * @param appFlavor              the running jarvis_app_flavor (full/bible/...)
     * @param category               the notification category
     * @param path                   the notification's in-app path (may be empty)
     * @param bibleCompanionInstalled whether com.jarvisos.app.bible is installed on this device
     */
    static boolean shouldPost(String appFlavor, String category, String path, boolean bibleCompanionInstalled) {
        String flavor = appFlavor == null ? "" : appFlavor.trim().toLowerCase();
        boolean bible = isBibleNotification(category, path);
        if (FLAVOR_BIBLE.equals(flavor)) {
            // The Bible app only shows Bible notifications, so its badge count is Bible-only.
            return bible;
        }
        if (FLAVOR_FULL.equals(flavor) && bible && bibleCompanionInstalled) {
            // The standalone Bible app owns Bible notifications when it is installed.
            return false;
        }
        return true;
    }
}
