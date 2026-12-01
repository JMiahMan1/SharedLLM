package com.jarvisos.app.widgets;

import android.app.Activity;
import android.appwidget.AppWidgetManager;
import android.content.Intent;
import android.os.Bundle;
import android.view.Gravity;
import android.view.View;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.ScrollView;
import android.widget.TextView;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import org.json.JSONArray;
import org.json.JSONObject;

/** Launcher configure activity for GameWidget: pick one game. */
public class ConfigureGameWidgetActivity extends Activity {
    private int appWidgetId = AppWidgetManager.INVALID_APPWIDGET_ID;
    private LinearLayout list;
    private ProgressBar progress;
    private TextView status;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        appWidgetId = getIntent().getIntExtra(
            AppWidgetManager.EXTRA_APPWIDGET_ID, AppWidgetManager.INVALID_APPWIDGET_ID);
        if (appWidgetId == AppWidgetManager.INVALID_APPWIDGET_ID) {
            finish();
            return;
        }
        setResult(Activity.RESULT_CANCELED);

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setBackgroundColor(0xFF0F172A);
        int pad = dp(20);
        root.setPadding(pad, pad, pad, pad);

        TextView heading = new TextView(this);
        heading.setText("Choose a game");
        heading.setTextColor(0xFFE2E8F0);
        heading.setTextSize(20);
        root.addView(heading);

        TextView sub = new TextView(this);
        sub.setText("The widget shows this game on the home screen and opens it with one tap. Add one widget per game.");
        sub.setTextColor(0xFF94A3B8);
        sub.setTextSize(13);
        sub.setPadding(0, dp(6), 0, dp(14));
        root.addView(sub);

        progress = new ProgressBar(this);
        progress.setIndeterminate(true);
        root.addView(progress);

        status = new TextView(this);
        status.setTextColor(0xFFF87171);
        status.setTextSize(13);
        status.setPadding(0, dp(8), 0, dp(8));
        root.addView(status);

        ScrollView scroll = new ScrollView(this);
        scroll.setLayoutParams(new LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f));
        list = new LinearLayout(this);
        list.setOrientation(LinearLayout.VERTICAL);
        scroll.addView(list);
        root.addView(scroll);

        Button cancel = new Button(this);
        cancel.setText("Cancel");
        cancel.setOnClickListener(v -> {
            setResult(Activity.RESULT_CANCELED);
            finish();
        });
        root.addView(cancel);

        setContentView(root);
        com.jarvisos.app.SystemBarPadding.apply(this, 0xFF0F172A);
        loadGames();
    }

    private void loadGames() {
        final ConfigureGameWidgetActivity activity = this;
        WidgetUpdater.onBackground(() -> {
            List<GameWidgetConfig> rows = new ArrayList<>();
            Set<String> seen = new HashSet<>();
            StringBuilder problem = new StringBuilder();
            // The Family shelf carries the games people actually play (with
            // their emoji); the arcade list adds the published arcade games.
            try {
                addGames(WidgetApi.get(activity, "/api/arcade/family"), rows, seen);
            } catch (Exception e) {
                problem.append(e.getMessage() != null ? e.getMessage() : "Could not load Family Games");
            }
            try {
                addGames(WidgetApi.get(activity, "/api/arcade/games"), rows, seen);
            } catch (Exception e) {
                if (problem.length() == 0) {
                    problem.append(e.getMessage() != null ? e.getMessage() : "Could not load games");
                }
            }
            final List<GameWidgetConfig> found = rows;
            final String message = problem.toString();
            WidgetUpdater.onMain(() -> showGames(found, message));
        });
    }

    private static void addGames(JSONObject reply, List<GameWidgetConfig> rows, Set<String> seen) {
        JSONArray games = reply == null ? null : reply.optJSONArray("games");
        if (games == null) return;
        for (int i = 0; i < games.length(); i++) {
            JSONObject game = games.optJSONObject(i);
            if (game == null) continue;
            String slug = game.optString("slug", "").trim();
            if (slug.isEmpty() || !seen.add(slug)) continue;
            String title = game.optString("title", "").trim();
            String emoji = game.optString("emoji", "").trim();
            if (emoji.isEmpty()) emoji = emojiFor(game.optString("category", ""));
            rows.add(new GameWidgetConfig(slug, title.isEmpty() ? slug : title, emoji));
        }
    }

    /** A friendly glyph for arcade games, which do not carry one. */
    static String emojiFor(String category) {
        switch (category == null ? "" : category.toLowerCase(Locale.ROOT)) {
            case "arcade": return "👾";
            case "classic": return "🕹️";
            case "puzzle": return "🧩";
            case "action": return "⚡";
            case "strategy": return "♟️";
            default: return "🎮";
        }
    }

    private void showGames(List<GameWidgetConfig> rows, String problem) {
        progress.setVisibility(View.GONE);
        if (rows.isEmpty()) {
            status.setText(problem.isEmpty()
                ? "No games found. Publish one on the Family Games shelf first."
                : problem);
            return;
        }
        if (!problem.isEmpty()) status.setText("Some games could not be loaded.");
        for (GameWidgetConfig game : rows) {
            TextView item = new TextView(this);
            String label = (game.emoji.isEmpty() ? "🎮" : game.emoji) + "  " + game.displayTitle();
            item.setText(label);
            item.setTextColor(0xFFE2E8F0);
            item.setTextSize(16);
            item.setGravity(Gravity.CENTER_VERTICAL);
            item.setPadding(dp(14), dp(14), dp(14), dp(14));
            item.setBackgroundColor(0xFF1E293B);
            LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
            lp.setMargins(0, 0, 0, dp(8));
            item.setLayoutParams(lp);
            item.setOnClickListener(v -> choose(game));
            list.addView(item);
        }
    }

    private void choose(GameWidgetConfig game) {
        GameWidgetConfig.save(this, appWidgetId, game);
        WidgetUpdater.pushGameWidgets(this);
        Intent result = new Intent();
        result.putExtra(AppWidgetManager.EXTRA_APPWIDGET_ID, appWidgetId);
        setResult(Activity.RESULT_OK, result);
        finish();
    }

    private int dp(int value) {
        return Math.round(value * getResources().getDisplayMetrics().density);
    }
}
