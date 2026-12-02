package com.jarvisos.app;

import com.jarvisos.app.widgets.GameWidgetPaths;

/** The small, persistent description of one game launcher shortcut. */
final class GameShortcut {
    final String slug;
    final String name;
    final String emoji;
    final int colour;
    final int colourTo;
    final long plays;
    final long lastPlayed;
    final int position;

    GameShortcut(String slug, String name, String emoji, int colour, int colourTo,
                 long plays, long lastPlayed, int position) {
        this.slug = slug;
        this.name = name;
        this.emoji = emoji == null ? "" : emoji;
        this.colour = colour;
        this.colourTo = colourTo;
        this.plays = Math.max(0, plays);
        this.lastPlayed = Math.max(0, lastPlayed);
        this.position = position;
    }

    String id() {
        return ShortcutPaths.gameId(slug);
    }

    String path() {
        return GameWidgetPaths.path(slug);
    }

    boolean valid() {
        return !name.trim().isEmpty()
            && ShortcutPaths.validGameId(id())
            && ShortcutPaths.validGamePath(path());
    }

    boolean playedRecently(long now) {
        return lastPlayed > 0 && lastPlayed >= now - GameShortcutPlanner.RECENT_MS;
    }
}
