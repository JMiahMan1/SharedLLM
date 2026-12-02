package com.jarvisos.app;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertNotNull;
import static org.junit.Assert.assertNull;
import static org.junit.Assert.assertTrue;

import java.util.Arrays;
import java.util.HashSet;
import java.util.Set;
import org.junit.Test;

/** The alias -> page mapping, the default drawer set and the pinned-shortcut fields. */
public class AppSectionsTest {

    @Test
    public void everyAliasOpensItsSectionRoute() {
        for (AppSections.Section section : AppSections.ALL) {
            assertEquals(section.route, AppSections.routeForComponent(section.aliasName()));
        }
    }

    @Test
    public void theAliasNamesAreTheOnesInTheManifest() {
        Set<String> aliases = new HashSet<>();
        for (AppSections.Section section : AppSections.ALL) {
            assertTrue(section.aliasName(), section.aliasName().startsWith(AppSections.ALIAS_PREFIX));
            assertTrue(section.aliasName(), aliases.add(section.aliasName()));
        }
        assertEquals(AppSections.ALL.size(), aliases.size());
    }

    @Test
    public void anUnknownAliasFallsBackToTheHomePage() {
        assertEquals("/", AppSections.routeForComponent("com.jarvisos.app.AppIconWhatever"));
    }

    @Test
    public void mainActivityItselfOpensNoSection() {
        assertEquals("", AppSections.routeForComponent(AppSections.MAIN_ACTIVITY));
        assertEquals("", AppSections.routeForComponent(null));
    }

    @Test
    public void onlyTheEightMainAppsStartInTheDrawer() {
        assertEquals(
                Arrays.asList("bible", "cameras", "music", "weather", "notes", "calendar", "family", "games"),
                AppSections.defaultEnabledIds());
    }

    @Test
    public void aKnownSectionIsFoundById() {
        AppSections.Section bible = AppSections.byId("bible");
        assertNotNull(bible);
        assertEquals("Bible", bible.label);
        assertEquals("/bible", bible.route);
    }

    @Test
    public void unknownSectionIdsAreRefused() {
        assertNull(AppSections.byId("does-not-exist"));
        assertNull(AppSections.byId(null));
        assertNull(AppSections.byId(""));
    }

    @Test
    public void aPinnedIconCarriesTheSectionNamePageAndIcon() {
        AppSections.Section games = AppSections.byId("games");
        assertNotNull(games);
        assertTrue(games.defaultEnabled);
        assertEquals("section:games", games.shortcutId());
        assertEquals("jarvis://open/family?tab=games", games.openUri());
        assertEquals("ic_section_games", games.iconName());
        assertEquals("Games", games.label);

        AppSections.Section lists = AppSections.byId("lists");
        assertNotNull(lists);
        assertFalse(lists.defaultEnabled);
        assertEquals("section:lists", lists.shortcutId());
        assertEquals("jarvis://open/lists", lists.openUri());
    }

    @Test
    public void everyRouteIsAnAppPage() {
        for (AppSections.Section section : AppSections.ALL) {
            String route = section.route;
            assertTrue(route, route.startsWith("/"));
            // A query (the Games tab) is part of the page, never a fragment.
            assertFalse(route, route.contains("#"));
        }
    }
}
