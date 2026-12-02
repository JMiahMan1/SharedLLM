package com.jarvisos.app;

import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

/** Chooses the dynamic games and chats that fit beside the manifest Music shortcut. */
final class GameShortcutPlanner {
    static final long RECENT_MS = 7L * 24L * 60L * 60L * 1000L;

    private static final Comparator<GameShortcut> FREQUENT = (a, b) -> {
        int byPlays = Long.compare(b.plays, a.plays);
        if (byPlays != 0) return byPlays;
        int byPlayed = Long.compare(b.lastPlayed, a.lastPlayed);
        if (byPlayed != 0) return byPlayed;
        int byPosition = Integer.compare(a.position, b.position);
        return byPosition != 0 ? byPosition : a.slug.compareTo(b.slug);
    };

    private static final Comparator<GameShortcut> RECENT = (a, b) -> {
        int byPlayed = Long.compare(b.lastPlayed, a.lastPlayed);
        if (byPlayed != 0) return byPlayed;
        return FREQUENT.compare(a, b);
    };

    private GameShortcutPlanner() {}

    /** The shelf's games once each, in shelf order, ignoring blanks and repeats. */
    static List<GameShortcut> unique(List<GameShortcut> games) {
        Map<String, GameShortcut> seen = new LinkedHashMap<>();
        for (GameShortcut game : games) {
            if (game != null && game.valid() && !seen.containsKey(game.id())) {
                seen.put(game.id(), game);
            }
        }
        return new ArrayList<>(seen.values());
    }

    /**
     * The games that still need a home-screen icon: the shelf order, without
     * the games the launcher already has pinned, so "add all" never asks twice.
     */
    static List<GameShortcut> missing(List<GameShortcut> games, Set<String> pinnedIds) {
        List<GameShortcut> missing = new ArrayList<>();
        for (GameShortcut game : unique(games)) {
            if (pinnedIds == null || !pinnedIds.contains(game.id())) missing.add(game);
        }
        return missing;
    }

    static int cap(int launcherCap, int manifestShortcuts, int preferredCap) {
        // Stay one slot under the launcher limit: the system silently trims
        // dynamic shortcuts published right at the cap, so leave headroom.
        return Math.max(0, Math.min(preferredCap, launcherCap - manifestShortcuts) - 1);
    }

    static List<String> ids(List<GameShortcut> games, List<String> chatIds, int cap, long now) {
        Set<String> chosen = new LinkedHashSet<>();
        if (cap <= 0) return new ArrayList<>(chosen);

        Map<String, GameShortcut> unique = new LinkedHashMap<>();
        for (GameShortcut game : games) {
            if (game != null && game.valid() && !unique.containsKey(game.id())) {
                unique.put(game.id(), game);
            }
        }
        List<GameShortcut> recent = new ArrayList<>();
        List<GameShortcut> older = new ArrayList<>();
        for (GameShortcut game : unique.values()) {
            (game.playedRecently(now) ? recent : older).add(game);
        }
        recent.sort(RECENT);
        older.sort(FREQUENT);

        // Each distinct chat keeps a slot, so recent games cannot crowd the
        // last one out; older games only fill what nobody else claimed.
        Set<String> chats = new LinkedHashSet<>();
        for (String id : chatIds) {
            if (ShortcutPaths.validChatId(id)) chats.add(id);
        }
        int gameSlots = Math.max(0, cap - chats.size());

        for (GameShortcut game : recent) add(chosen, game.id(), gameSlots);
        for (String id : chats) add(chosen, id, cap);
        for (GameShortcut game : older) add(chosen, game.id(), cap);
        return new ArrayList<>(chosen);
    }

    private static void add(Set<String> chosen, String id, int cap) {
        if (chosen.size() < cap) chosen.add(id);
    }
}
