package com.jarvisos.app;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertNull;

import org.junit.Test;

/** Every notice path maps to the app icon whose page it opens. */
public class NotificationSectionsTest {

    @Test
    public void everySectionRouteUsesThatSectionsShortcut() {
        for (AppSections.Section section : AppSections.ALL) {
            assertEquals(section.id, section.shortcutId(), NotificationSections.shortcutId(section.route));
        }
    }

    @Test
    public void aPageBelowASectionStillBelongsToIt() {
        assertEquals("section:bible", NotificationSections.shortcutId("/bible/read/3"));
        assertEquals("section:notes", NotificationSections.shortcutId("/notes?note=shopping"));
        assertEquals("section:calendar", NotificationSections.shortcutId("/calendar#today"));
    }

    @Test
    public void aChatIsTheFamilyIcon() {
        assertEquals("section:family", NotificationSections.shortcutId("/family?chat=abc123"));
        assertEquals("section:family", NotificationSections.shortcutId("/family"));
        assertEquals("section:family", NotificationSections.shortcutId("/family?person=leo"));
    }

    @Test
    public void theGamesShelfAndOneGameHaveTheirOwnIcons() {
        assertEquals("section:games", NotificationSections.shortcutId("/family?tab=games"));
        assertEquals("game:chess", NotificationSections.shortcutId("/family?tab=games&play=chess"));
        // Deep links sort their query keys, so play comes before tab.
        assertEquals("game:chess", NotificationSections.shortcutId("/family?play=chess&tab=games"));
        assertEquals("game:my.game", NotificationSections.shortcutId("/family?play=my.game&tab=games"));
    }

    @Test
    public void aPathThatOnlyLooksLikeASectionIsNotOne() {
        assertNull(NotificationSections.shortcutId("/biblex"));
        assertNull(NotificationSections.shortcutId("/settings?tab=icons"));
        assertNull(NotificationSections.shortcutId("https://example.com/bible"));
        assertNull(NotificationSections.shortcutId(""));
        assertNull(NotificationSections.shortcutId(null));
    }

    @Test
    public void noticesFromTheCategoriesLandOnTheirIcons() {
        String bible = "{\"category\":\"bible\",\"title\":\"Verse\",\"body\":\"Read it\","
            + "\"data\":{\"url\":\"/bible?focus=v1\"}}";
        String notes = "{\"category\":\"notes\",\"title\":\"Note\",\"body\":\"Shared\","
            + "\"data\":{\"url\":\"/notes?note=x\"}}";
        String game = "{\"category\":\"games\",\"title\":\"Rematch\",\"body\":\"Chess\","
            + "\"data\":{\"link\":{\"path\":\"/family\",\"query\":{\"tab\":\"games\",\"play\":\"chess\"}}}}";
        String chat = "{\"category\":\"chat\",\"title\":\"Sam\",\"body\":\"Hi\","
            + "\"data\":{\"url\":\"/family?chat=t1\"}}";
        assertEquals("section:bible", NotificationSections.shortcutId(PushNotice.parse(bible).path));
        assertEquals("section:notes", NotificationSections.shortcutId(PushNotice.parse(notes).path));
        assertEquals("game:chess", NotificationSections.shortcutId(PushNotice.parse(game).path));
        assertEquals("section:family", NotificationSections.shortcutId(PushNotice.parse(chat).path));
    }
}
