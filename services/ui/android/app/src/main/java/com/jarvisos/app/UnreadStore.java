package com.jarvisos.app;

import android.content.Context;
import android.content.SharedPreferences;
import com.jarvisos.app.widgets.WidgetUpdater;
import java.util.Map;

/**
 * Keeps {@link UnreadCounts} in SharedPreferences and refreshes the 1x1
 * section and game widgets whenever a count changes.
 *
 * <p>The notification key is what makes a repeat post of the same tag count
 * once. It is stored beside the count, so a dismissal after the app process
 * was killed still finds the shortcut it belongs to.
 */
public final class UnreadStore {
    private static final String PREFS = "jarvis_unread_counts";
    private static final String COUNT_PREFIX = "c:";
    private static final String ACTIVE_PREFIX = "a:";

    private UnreadStore() {}

    public static int count(Context context, String shortcutId) {
        return load(context).count(shortcutId);
    }

    public static String label(int count) {
        return UnreadCounts.label(count);
    }

    /** One notice was posted: count it toward its section or game. */
    public static void post(Context context, String shortcutId, String notificationKey) {
        if (shortcutId == null || notificationKey == null) return;
        UnreadCounts counts = load(context);
        String previous = counts.active.get(notificationKey);
        if (shortcutId.equals(previous)) return;
        counts.post(shortcutId, notificationKey);
        save(context, counts);
        refresh(context);
    }

    /** A notice was dismissed or replaced away: give its shortcut one back. */
    public static void dismiss(Context context, String notificationKey) {
        if (notificationKey == null) return;
        UnreadCounts counts = load(context);
        if (counts.active.get(notificationKey) == null) return;
        counts.dismiss(notificationKey);
        save(context, counts);
        refresh(context);
    }

    /** The section or game was opened: clear its count. */
    public static void clear(Context context, String shortcutId) {
        if (shortcutId == null) return;
        UnreadCounts counts = load(context);
        boolean hadCount = counts.count(shortcutId) > 0;
        boolean hadActive = counts.active.containsValue(shortcutId);
        if (!hadCount && !hadActive) return;
        counts.clear(shortcutId);
        save(context, counts);
        refresh(context);
    }

    /** Opening a page clears the icon that page belongs to, when it has one. */
    public static void clearPath(Context context, String path) {
        clear(context, NotificationSections.shortcutId(path));
    }

    /** Nothing is unread after signing out or clearing every notice. */
    public static void clearAll(Context context) {
        UnreadCounts counts = load(context);
        if (counts.counts.isEmpty() && counts.active.isEmpty()) return;
        counts.clearAll();
        save(context, counts);
        refresh(context);
    }

    private static UnreadCounts load(Context context) {
        UnreadCounts counts = new UnreadCounts();
        SharedPreferences prefs = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
        for (Map.Entry<String, ?> entry : prefs.getAll().entrySet()) {
            String key = entry.getKey();
            Object value = entry.getValue();
            if (key.startsWith(COUNT_PREFIX) && value instanceof Integer) {
                counts.counts.put(key.substring(COUNT_PREFIX.length()), (Integer) value);
            } else if (key.startsWith(ACTIVE_PREFIX) && value instanceof String) {
                counts.active.put(key.substring(ACTIVE_PREFIX.length()), (String) value);
            }
        }
        return counts;
    }

    private static void save(Context context, UnreadCounts counts) {
        SharedPreferences.Editor edit = context
                .getSharedPreferences(PREFS, Context.MODE_PRIVATE)
                .edit()
                .clear();
        for (Map.Entry<String, Integer> entry : counts.counts.entrySet()) {
            if (entry.getValue() > 0) edit.putInt(COUNT_PREFIX + entry.getKey(), entry.getValue());
        }
        for (Map.Entry<String, String> entry : counts.active.entrySet()) {
            edit.putString(ACTIVE_PREFIX + entry.getKey(), entry.getValue());
        }
        edit.apply();
    }

    private static void refresh(Context context) {
        WidgetUpdater.pushSectionWidgets(context);
        WidgetUpdater.pushGameWidgets(context);
    }
}
