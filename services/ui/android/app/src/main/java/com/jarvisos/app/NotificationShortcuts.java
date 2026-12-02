package com.jarvisos.app;

import android.content.Context;
import androidx.core.content.pm.ShortcutInfoCompat;
import androidx.core.content.pm.ShortcutManagerCompat;
import androidx.core.graphics.drawable.IconCompat;
import java.util.Collections;
import java.util.List;

/**
 * Publishes the shortcut a notification names, so launchers that badge a
 * shortcut by its id (Pixel, Launcher3) always find it. The ids are exactly
 * the home-screen shortcuts': {@code section:<id>} and {@code game:<slug>}.
 *
 * <p>A section shortcut is published only when a notification for it is
 * posted, and ranks after every chat and game, so the long-press list still
 * leads with the people and games the person uses. It is not long-lived: a
 * MessagingStyle chat notification tied to a long-lived shortcut would become
 * a conversation of its own, merging every chat into one "Family" thread.
 * Only the notification's own shortcut is added on demand, and never by
 * evicting a chat or game the person put in the long-press list.
 */
final class NotificationShortcuts {

    /** After every chat and game shortcut, which are ranked from zero. */
    static final int SECTION_RANK = 100;

    private NotificationShortcuts() {}

    static void publishForPath(Context context, String path) {
        publish(context, NotificationSections.shortcutId(path));
    }

    static void publish(Context context, String shortcutId) {
        if (shortcutId == null || shortcutId.isEmpty()) return;
        try {
            List<ShortcutInfoCompat> dynamic = ShortcutManagerCompat.getDynamicShortcuts(context);
            for (ShortcutInfoCompat shortcut : dynamic) {
                if (shortcutId.equals(shortcut.getId())) {
                    // Refresh its timestamp, but keep the launcher's copy.
                    ShortcutManagerCompat.pushDynamicShortcut(context, build(context, shortcutId));
                    return;
                }
            }
            if (dynamic.size() >= cap(context)) {
                // Make room by dropping another section icon, never a chat or game.
                ShortcutInfoCompat oldest = null;
                for (ShortcutInfoCompat shortcut : dynamic) {
                    if (!shortcut.getId().startsWith(AppSections.SHORTCUT_PREFIX)) continue;
                    if (shortcut.getId().equals(shortcutId)) continue;
                    if (oldest == null
                            || shortcut.getLastChangedTimestamp() < oldest.getLastChangedTimestamp()) {
                        oldest = shortcut;
                    }
                }
                if (oldest == null) return;
                ShortcutManagerCompat.removeDynamicShortcuts(context,
                        Collections.singletonList(oldest.getId()));
            }
            ShortcutInfoCompat info = build(context, shortcutId);
            if (info != null) ShortcutManagerCompat.pushDynamicShortcut(context, info);
        } catch (RuntimeException ignored) {
            // A launcher that refuses shortcuts must not stop a notification.
        }
    }

    /** Visible to the unit test so it can inspect what the launcher receives. */
    static ShortcutInfoCompat build(Context context, String shortcutId) {
        if (shortcutId.startsWith(AppSections.SHORTCUT_PREFIX)) {
            AppSections.Section section = AppSections.byId(
                    shortcutId.substring(AppSections.SHORTCUT_PREFIX.length()));
            if (section == null) return null;
            int icon = AppIconsPlugin.iconResource(context, section);
            if (icon == 0) return null;
            return new ShortcutInfoCompat.Builder(context, shortcutId)
                    .setShortLabel(section.label)
                    .setLongLabel(section.label)
                    .setIcon(IconCompat.createWithResource(context, icon))
                    .setIntent(AppIconsPlugin.openIntent(context, section))
                    .setRank(SECTION_RANK)
                    .build();
        }
        if (ShortcutPaths.validGameId(shortcutId)) {
            String slug = shortcutId.substring(ShortcutPaths.GAME_ID_PREFIX.length());
            String label = slug;
            String emoji = "🎮";
            int colour = 0xFF6D28D9;
            int colourTo = GameIconArt.gradientEnd(colour);
            for (GameShortcut game : GameShortcutStore.list(context)) {
                if (game.id().equals(shortcutId)) {
                    label = game.name;
                    emoji = game.emoji;
                    colour = game.colour;
                    colourTo = game.colourTo;
                    break;
                }
            }
            return new ShortcutInfoCompat.Builder(context, shortcutId)
                    .setShortLabel(label)
                    .setLongLabel(label)
                    .setIcon(IconCompat.createWithBitmap(GameIconArt.roundIcon(192, colour, colourTo,
                            emoji, "", label)))
                    .setIntent(AppIconsPlugin.openIntent(context,
                            new AppSections.Section(slug, label, ShortcutPaths.gamePath(slug), false)))
                    .setRank(0)
                    .build();
        }
        return null;
    }

    /** Dynamic slots left beside the manifest shortcuts and one slot of headroom. */
    private static int cap(Context context) {
        int launcherCap = ShortcutManagerCompat.getMaxShortcutCountPerActivity(context);
        int manifest = ShortcutManagerCompat.getShortcuts(
                context, ShortcutManagerCompat.FLAG_MATCH_MANIFEST).size();
        return GameShortcutPlanner.cap(launcherCap, manifest, Integer.MAX_VALUE);
    }
}
