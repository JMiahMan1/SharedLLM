package com.jarvisos.app;

import static org.junit.Assert.assertEquals;

import java.util.Arrays;
import java.util.Collections;
import java.util.HashSet;
import java.util.List;

import org.junit.Test;

public class GameShortcutPlannerTest {
    private static final long NOW = 1_800_000_000_000L;

    private static GameShortcut game(String slug, long plays, long lastPlayed, int position) {
        return new GameShortcut(slug, slug, "🎮", 0xff123456, 0xff654321,
            plays, lastPlayed, position);
    }

    @Test
    public void recentGamesComeBeforeChatsAndFrequentOlderGamesFillTheRest() {
        List<GameShortcut> games = Arrays.asList(
            game("older-popular", 100, NOW - GameShortcutPlanner.RECENT_MS - 1, 0),
            game("recent-older", 2, NOW - 20_000, 1),
            game("recent-newer", 1, NOW - 10_000, 2),
            game("older-unplayed", 0, 0, 3));
        List<String> chats = Arrays.asList("chat:alex", "chat:sam");

        assertEquals(Arrays.asList(
            "game:recent-newer", "game:recent-older", "chat:alex", "chat:sam", "game:older-popular"),
            GameShortcutPlanner.ids(games, chats, 5, NOW));
    }

    @Test
    public void capAndDeduplicationNeverDropMusicImplicitly() {
        List<GameShortcut> games = Arrays.asList(
            game("one", 4, NOW - 1_000, 0),
            game("two", 3, NOW - 2_000, 1),
            game("three", 2, NOW - 3_000, 2));
        assertEquals(Arrays.asList("game:one", "game:two", "chat:alex"),
            GameShortcutPlanner.ids(games, Arrays.asList("chat:alex", "chat:alex"), 3, NOW));
        assertEquals(3, GameShortcutPlanner.cap(5, 1, 4));
        assertEquals(0, GameShortcutPlanner.cap(1, 1, 4));
    }

    @Test
    public void frequencyOrdersGamesOutsideTheRecentWindow() {
        List<GameShortcut> games = Arrays.asList(
            game("low", 1, 0, 0), game("high", 50, 0, 1), game("middle", 5, 0, 2));
        assertEquals(Arrays.asList("chat:alex", "game:high", "game:middle", "game:low"),
            GameShortcutPlanner.ids(games, Collections.singletonList("chat:alex"), 4, NOW));
    }

    @Test
    public void everyGameUsesTheExistingPlayDeepLink() {
        assertEquals("/family?tab=games&play=family-cloud-hop",
            game("family-cloud-hop", 0, 0, 0).path());
    }

    @Test
    public void addAllSkipsGamesTheLauncherAlreadyHas() {
        List<GameShortcut> shelf = Arrays.asList(
            game("cloud-hop", 1, 0, 0),
            game("petal-swap", 2, 0, 1),
            game("orbit-guard", 3, 0, 2));

        List<GameShortcut> missing = GameShortcutPlanner.missing(
            shelf, new HashSet<>(Arrays.asList("game:petal-swap")));

        assertEquals(Arrays.asList("game:cloud-hop", "game:orbit-guard"),
            Arrays.asList(missing.get(0).id(), missing.get(1).id()));
    }

    @Test
    public void addAllUsesTheShelfOnceEvenWhenGamesRepeat() {
        List<GameShortcut> shelf = Arrays.asList(
            game("cloud-hop", 1, 0, 0),
            game("cloud-hop", 9, 0, 3),
            game("petal-swap", 2, 0, 1));

        List<GameShortcut> missing = GameShortcutPlanner.missing(shelf, Collections.emptySet());

        assertEquals(2, missing.size());
        assertEquals("game:cloud-hop", missing.get(0).id());
        assertEquals("game:petal-swap", missing.get(1).id());
    }
}
