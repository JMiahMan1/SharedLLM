package com.jarvisos.app.widgets;

import org.json.JSONArray;
import org.json.JSONObject;

import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Set;

/** Turns the Family shelf into rows for the widget and launcher game pickers. */
public final class GameWidgetPicker {
    private GameWidgetPicker() {}

    public static List<GameWidgetConfig> family(JSONObject reply) {
        List<GameWidgetConfig> out = new ArrayList<>();
        if (reply == null) return out;
        JSONArray games = reply.optJSONArray("games");
        if (games == null) return out;
        Set<String> seen = new HashSet<>();
        for (int i = 0; i < games.length(); i++) {
            JSONObject game = games.optJSONObject(i);
            if (game == null) continue;
            String slug = game.optString("slug").trim();
            if (slug.isEmpty() || !seen.add(slug)) continue;
            JSONObject art = game.optJSONObject("art");
            String from = art == null ? "" : art.optString("from");
            String to = art == null ? "" : art.optString("to");
            out.add(new GameWidgetConfig(slug, game.optString("title"),
                game.optString("emoji"), from, to));
        }
        return out;
    }
}
