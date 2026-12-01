package com.jarvisos.app.widgets;

import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Set;
import org.json.JSONArray;
import org.json.JSONObject;

/**
 * The games the single-game widget's picker offers: the Family Games shelf
 * only (/api/arcade/family). Arcade games are not offered: the widget's tap
 * opens ?play=&lt;slug&gt;, which the Family Games shelf handles, and Arcade
 * cards carry no emoji of their own. Pure, so it is tested on the JVM.
 */
public final class GameWidgetPicker {

    private GameWidgetPicker() {}

    /** One row per shelf game, de-duplicated by slug, in the shelf's own order. */
    public static List<GameWidgetConfig> family(JSONObject reply) {
        List<GameWidgetConfig> rows = new ArrayList<>();
        Set<String> seen = new HashSet<>();
        JSONArray games = reply == null ? null : reply.optJSONArray("games");
        for (int i = 0; games != null && i < games.length(); i++) {
            JSONObject game = games.optJSONObject(i);
            if (game == null) continue;
            String slug = game.optString("slug", "").trim();
            if (slug.isEmpty() || !seen.add(slug)) continue;
            String title = game.optString("title", "").trim();
            String emoji = game.optString("emoji", "").trim();
            rows.add(new GameWidgetConfig(slug, title.isEmpty() ? slug : title, emoji));
        }
        return rows;
    }
}
