package com.jarvisos.app.widgets;

import android.content.Context;

import org.json.JSONException;
import org.json.JSONObject;

import java.util.ArrayList;
import java.util.List;

/** One selected game and its art, saved for a home-screen widget. */
public final class GameWidgetConfig {
    private static final String PREFS = "jarvis_game_widgets";
    public final String slug;
    public final String title;
    public final String emoji;
    public final String colour;
    public final String colourTo;

    public GameWidgetConfig(String slug, String title, String emoji) {
        this(slug, title, emoji, "", "");
    }

    public GameWidgetConfig(String slug, String title, String emoji, String colour, String colourTo) {
        this.slug = slug;
        this.title = title;
        this.emoji = emoji;
        this.colour = colour == null ? "" : colour;
        this.colourTo = colourTo == null ? "" : colourTo;
    }

    public String displayTitle() {
        return title == null || title.trim().isEmpty() ? slug : title;
    }

    static GameWidgetConfig load(Context context, int appWidgetId) {
        String raw = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
            .getString("w_" + appWidgetId, null);
        if (raw == null) return null;
        try {
            JSONObject o = new JSONObject(raw);
            String slug = o.optString("slug");
            if (slug.isEmpty()) return null;
            return new GameWidgetConfig(slug, o.optString("title"),
                o.optString("emoji"), o.optString("colour"), o.optString("colourTo"));
        } catch (JSONException e) {
            return null;
        }
    }

    static void save(Context context, int appWidgetId, GameWidgetConfig config) {
        JSONObject o = new JSONObject();
        try {
            o.put("slug", config.slug);
            o.put("title", config.title);
            o.put("emoji", config.emoji);
            o.put("colour", config.colour);
            o.put("colourTo", config.colourTo);
        } catch (JSONException ignored) {
            // The values are plain strings.
        }
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit()
            .putString("w_" + appWidgetId, o.toString()).apply();
    }

    static void delete(Context context, int appWidgetId) {
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit()
            .remove("w_" + appWidgetId).apply();
    }

    static List<Integer> allIds(Context context) {
        List<Integer> ids = new ArrayList<>();
        for (String key : context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getAll().keySet()) {
            if (!key.startsWith("w_")) continue;
            try {
                ids.add(Integer.parseInt(key.substring(2)));
            } catch (NumberFormatException ignored) {
                // Ignore a malformed preference rather than breaking every widget.
            }
        }
        return ids;
    }
}
