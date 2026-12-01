package com.jarvisos.app.widgets;

import android.content.Context;
import android.content.SharedPreferences;
import android.util.Log;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import org.json.JSONObject;

/** Per-appWidgetId choice for the single-game home-screen widget. */
final class GameWidgetConfig {
    private static final String TAG = "GameWidgetConfig";
    private static final String PREFS = "jarvis_game_widgets";

    final String slug;
    final String title;
    final String emoji;

    GameWidgetConfig(String slug, String title, String emoji) {
        this.slug = slug != null ? slug : "";
        this.title = title != null ? title : "";
        this.emoji = emoji != null ? emoji : "";
    }

    String displayTitle() {
        return title.trim().isEmpty() ? slug : title;
    }

    private static SharedPreferences prefs(Context context) {
        return context.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
    }

    static GameWidgetConfig load(Context context, int appWidgetId) {
        String raw = prefs(context).getString(key(appWidgetId), null);
        if (raw == null || raw.isEmpty()) return null;
        try {
            JSONObject o = new JSONObject(raw);
            String slug = o.optString("slug", "");
            if (slug.isEmpty()) return null;
            return new GameWidgetConfig(slug, o.optString("title", ""), o.optString("emoji", ""));
        } catch (Exception e) {
            Log.w(TAG, "load failed for " + appWidgetId + ": " + e.getMessage());
            return null;
        }
    }

    static void save(Context context, int appWidgetId, GameWidgetConfig config) {
        try {
            JSONObject o = new JSONObject();
            o.put("slug", config.slug);
            o.put("title", config.title);
            o.put("emoji", config.emoji);
            prefs(context).edit().putString(key(appWidgetId), o.toString()).apply();
        } catch (Exception e) {
            Log.w(TAG, "save failed: " + e.getMessage());
        }
    }

    static void delete(Context context, int appWidgetId) {
        prefs(context).edit().remove(key(appWidgetId)).apply();
    }

    static List<Integer> allIds(Context context) {
        List<Integer> out = new ArrayList<>();
        Map<String, ?> all = prefs(context).getAll();
        for (String k : all.keySet()) {
            if (k.startsWith("w_")) {
                try {
                    out.add(Integer.parseInt(k.substring(2)));
                } catch (NumberFormatException ignored) {
                }
            }
        }
        return out;
    }

    private static String key(int appWidgetId) {
        return "w_" + appWidgetId;
    }
}
