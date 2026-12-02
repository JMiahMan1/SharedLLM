package com.jarvisos.app;

import java.util.HashMap;
import java.util.Iterator;
import java.util.Map;

/**
 * Unread counts per launcher shortcut: a section ({@code section:<id>}) or one
 * game ({@code game:<slug>}).
 *
 * <p>A notification key is remembered while its notice is on screen, so a
 * newer notice that replaces the same tag ({@link PushNotice#notificationId})
 * does not count twice. Dismissing the notice decrements its shortcut, and
 * opening the section clears it. Pure, so the arithmetic is tested on the JVM;
 * {@link UnreadStore} keeps it in SharedPreferences.
 */
final class UnreadCounts {
    /** Above this the widgets print "99+" instead of a longer number. */
    static final int SHOWN_MAX = 99;

    /** Shortcut id to count. A missing entry means zero. */
    final Map<String, Integer> counts = new HashMap<>();
    /** Notification key to the shortcut it currently counts toward. */
    final Map<String, String> active = new HashMap<>();

    int count(String shortcutId) {
        if (shortcutId == null) return 0;
        Integer value = counts.get(shortcutId);
        return value == null ? 0 : value;
    }

    /** One notice appeared: count it once per shortcut, even if its tag is replaced. */
    int post(String shortcutId, String notificationKey) {
        if (shortcutId == null || shortcutId.isEmpty()
                || notificationKey == null || notificationKey.isEmpty()) {
            return count(shortcutId);
        }
        String previous = active.put(notificationKey, shortcutId);
        if (shortcutId.equals(previous)) return count(shortcutId);
        if (previous != null) decrement(previous);
        int next = count(shortcutId) + 1;
        counts.put(shortcutId, next);
        return next;
    }

    /** A notice was dismissed or cleared: give its shortcut one back. */
    int dismiss(String notificationKey) {
        if (notificationKey == null) return -1;
        String shortcutId = active.remove(notificationKey);
        if (shortcutId == null) return -1;
        return decrement(shortcutId);
    }

    /** The section or game was opened: nothing there is unread any more. */
    void clear(String shortcutId) {
        if (shortcutId == null) return;
        counts.remove(shortcutId);
        Iterator<Map.Entry<String, String>> it = active.entrySet().iterator();
        while (it.hasNext()) {
            if (shortcutId.equals(it.next().getValue())) it.remove();
        }
    }

    void clearAll() {
        counts.clear();
        active.clear();
    }

    /** What a 1x1 icon prints: nothing at zero, "99+" past the cap. */
    static String label(int count) {
        if (count <= 0) return "";
        if (count > SHOWN_MAX) return "99+";
        return String.valueOf(count);
    }

    private int decrement(String shortcutId) {
        int next = Math.max(0, count(shortcutId) - 1);
        if (next == 0) {
            counts.remove(shortcutId);
        } else {
            counts.put(shortcutId, next);
        }
        return next;
    }
}
