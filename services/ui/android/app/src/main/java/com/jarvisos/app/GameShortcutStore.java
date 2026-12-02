package com.jarvisos.app;

import android.content.Context;
import android.content.SharedPreferences;

import org.json.JSONException;
import org.json.JSONObject;

import java.util.ArrayList;
import java.util.Comparator;
import java.util.List;
import java.util.Map;

/** Game art and play history available to the launcher without a web view. */
final class GameShortcutStore {
    private static final String PREFS = "jarvis_game_shortcuts";

    private GameShortcutStore() {}

    static synchronized GameShortcut put(Context ctx, GameShortcut game) {
        if (game == null || !game.valid()) return null;
        GameShortcut old = read(prefs(ctx).getString(game.id(), ""));
        GameShortcut merged = new GameShortcut(
            game.slug, game.name, game.emoji, game.colour, game.colourTo,
            Math.max(game.plays, old == null ? 0 : old.plays),
            Math.max(game.lastPlayed, old == null ? 0 : old.lastPlayed),
            game.position);
        JSONObject json = toJson(merged);
        prefs(ctx).edit().putString(merged.id(), json.toString()).apply();
        return merged;
    }

    static List<GameShortcut> list(Context ctx) {
        List<GameShortcut> games = new ArrayList<>();
        for (Map.Entry<String, ?> row : prefs(ctx).getAll().entrySet()) {
            Object value = row.getValue();
            if (!(value instanceof String)) continue;
            GameShortcut game = read((String) value);
            if (game != null) games.add(game);
        }
        games.sort(Comparator.comparingInt((GameShortcut game) -> game.position)
            .thenComparing(game -> game.name, String.CASE_INSENSITIVE_ORDER));
        return games;
    }

    private static SharedPreferences prefs(Context ctx) {
        return ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
    }

    private static GameShortcut read(String value) {
        if (value == null || value.isEmpty()) return null;
        try {
            JSONObject row = new JSONObject(value);
            GameShortcut game = new GameShortcut(
                row.optString("slug"), row.optString("name"), row.optString("emoji"),
                row.optInt("colour"), row.optInt("colourTo", row.optInt("colour")),
                row.optLong("plays"), row.optLong("lastPlayed"), row.optInt("position"));
            return game.valid() ? game : null;
        } catch (JSONException e) {
            return null;
        }
    }

    private static JSONObject toJson(GameShortcut game) {
        JSONObject row = new JSONObject();
        try {
            row.put("slug", game.slug);
            row.put("name", game.name);
            row.put("emoji", game.emoji);
            row.put("colour", game.colour);
            row.put("colourTo", game.colourTo);
            row.put("plays", game.plays);
            row.put("lastPlayed", game.lastPlayed);
            row.put("position", game.position);
        } catch (JSONException e) {
            throw new IllegalStateException(e);
        }
        return row;
    }
}
