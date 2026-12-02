package com.jarvisos.app.widgets;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertTrue;

import java.util.List;
import org.json.JSONArray;
import org.json.JSONObject;
import org.junit.Test;

/** Desktop-JVM tests for the single-game widget picker's choices. */
public class GameWidgetPickerTest {

    private static JSONObject game(String slug, String title, String emoji) throws Exception {
        return new JSONObject().put("slug", slug).put("title", title).put("emoji", emoji);
    }

    @Test
    public void buildsRowsOnlyFromTheFamilyShelf() throws Exception {
        // The reply to /api/arcade/family, and nothing else: arcade games are
        // not offered, because the widget's tap opens the family shelf's ?play=.
        JSONObject reply = new JSONObject().put("games", new JSONArray()
            .put(game("family-cloud-hop", "Cloud Hop", "☁️")
                .put("art", new JSONObject().put("from", "#123456").put("to", "#654321")))
            .put(game("family-jubilee", "Jubilee!", "🎺"))
            // A repeated slug and a row without a slug do not make rows.
            .put(game("family-cloud-hop", "Cloud Hop again", "☁️"))
            .put(new JSONObject().put("title", "No slug")));
        List<GameWidgetConfig> rows = GameWidgetPicker.family(reply);
        assertEquals(2, rows.size());
        assertEquals("family-cloud-hop", rows.get(0).slug);
        assertEquals("Cloud Hop", rows.get(0).title);
        assertEquals("☁️", rows.get(0).emoji);
        assertEquals("#123456", rows.get(0).colour);
        assertEquals("#654321", rows.get(0).colourTo);
        assertEquals("family-jubilee", rows.get(1).slug);
        assertEquals("Jubilee!", rows.get(1).displayTitle());
        assertEquals("🎺", rows.get(1).emoji);
    }

    @Test
    public void aGameWithoutATitleUsesItsSlug() throws Exception {
        JSONObject reply = new JSONObject().put("games", new JSONArray()
            .put(new JSONObject().put("slug", "family-checkers").put("emoji", "♟️")));
        GameWidgetConfig row = GameWidgetPicker.family(reply).get(0);
        assertEquals("family-checkers", row.displayTitle());
    }

    @Test
    public void savedConfigsWithoutArtKeepWorking() {
        GameWidgetConfig old = new GameWidgetConfig("family-checkers", "Checkers", "♟️");
        assertEquals("", old.colour);
        assertEquals("", old.colourTo);
    }

    @Test
    public void anEmptyOrMissingShelfMeansNoRows() throws Exception {
        assertTrue(GameWidgetPicker.family(null).isEmpty());
        assertTrue(GameWidgetPicker.family(new JSONObject()).isEmpty());
        assertTrue(GameWidgetPicker.family(new JSONObject().put("games", new JSONArray())).isEmpty());
    }
}
