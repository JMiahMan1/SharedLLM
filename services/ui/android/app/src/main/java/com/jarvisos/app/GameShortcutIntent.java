package com.jarvisos.app;

import android.content.Context;
import android.content.Intent;
import android.graphics.Bitmap;
import android.graphics.Color;
import android.net.Uri;

import androidx.core.content.pm.ShortcutInfoCompat;
import androidx.core.graphics.drawable.IconCompat;

import com.jarvisos.app.widgets.GameWidgetConfig;
import com.jarvisos.app.widgets.GameWidgetPaths;

/**
 * The launcher shortcut for one Family game: a stable id, its name and the
 * one-shot deep link that opens it. The id and path mirror gameShortcutId and
 * gameShortcutPath in services/ui/src/plugins/gameShortcut.ts, so pinning the
 * same game from the launcher or from the web updates one icon, not two.
 *
 * <p>The id, label and path are pure and tested on the JVM; {@link #shortcut}
 * is the Android half that draws the game's art and builds the shortcut.
 */
public final class GameShortcutIntent {

    private GameShortcutIntent() {}

    /** "game:" plus the slug, the id the web plugin pins the same game under. */
    public static String id(String slug) {
        return ShortcutPaths.gameId(trim(slug));
    }

    /** The game's title, or its slug when the shelf has no title. */
    public static String label(String title, String slug) {
        String name = trim(title);
        return name.isEmpty() ? trim(slug) : name;
    }

    /** The SPA page that starts this game; empty slugs fall back to the shelf. */
    public static String path(String slug) {
        return GameWidgetPaths.path(trim(slug));
    }

    /** Whether the slug makes a shortcut the launcher and the SPA both accept. */
    public static boolean valid(String slug) {
        String value = trim(slug);
        return !value.isEmpty()
            && ShortcutPaths.validGameId(ShortcutPaths.gameId(value))
            && ShortcutPaths.validGamePath(GameWidgetPaths.path(value));
    }

    /** The pinned shortcut: the game's art, its name, and its page. */
    static ShortcutInfoCompat shortcut(Context context, GameWidgetConfig game) {
        return shortcut(context, game.slug, game.title, game.emoji,
            colour(game), colourTo(game));
    }

    /**
     * One code path for every game shortcut, so the pinned icon, the
     * long-press list and the picker all show the same art.
     */
    static ShortcutInfoCompat shortcut(Context context, String slug, String title, String emoji,
                                       int colour, int colourTo) {
        String label = label(title, slug);
        String path = path(slug);
        Bitmap art = GameIconArt.bitmap(ChatShortcutPlugin.ICON_PX, ChatShortcutPlugin.VISIBLE_PX,
            colour, colourTo, emoji, "", label);
        Intent open = new Intent(context, MainActivity.class)
            .setAction(Intent.ACTION_VIEW)
            // One data URI per game, like a notification's, so two are never merged.
            .setData(Uri.parse("jarvis://open" + path))
            .putExtra(PushNotifier.EXTRA_OPEN_PATH, path)
            // MainActivity is singleTask: a running Jarvis gets onNewIntent and opens the game.
            .addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP | Intent.FLAG_ACTIVITY_CLEAR_TOP);
        return new ShortcutInfoCompat.Builder(context, id(slug))
            .setShortLabel(label)
            .setLongLabel(label)
            // The launcher draws the small Jarvis badge at the bottom right of
            // a pinned shortcut itself, so the art carries no badge of its own.
            .setIcon(IconCompat.createWithAdaptiveBitmap(art))
            .setIntent(open)
            .setRank(0)
            .build();
    }

    /** The shelf's gradient start, or the calm default when it has no art. */
    static int colour(GameWidgetConfig game) {
        return ChatShortcutPlugin.parseColour(game.colour);
    }

    /** The shelf's gradient end, or a darker shade of the start when it has none. */
    static int colourTo(GameWidgetConfig game) {
        if (game.colourTo != null && game.colourTo.matches("#[0-9a-fA-F]{6}")) {
            try {
                return Color.parseColor(game.colourTo);
            } catch (IllegalArgumentException ignored) {
                // The generated shade below.
            }
        }
        return GameIconArt.gradientEnd(colour(game));
    }

    private static String trim(String value) {
        return value == null ? "" : value.trim();
    }
}
