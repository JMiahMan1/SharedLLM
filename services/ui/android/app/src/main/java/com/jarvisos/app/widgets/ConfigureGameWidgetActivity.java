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
import java.util.List;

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
            // The picker lists the Family Games shelf only: the widget's tap
            // opens ?play=<slug>, which the Family Games shelf handles, and
            // Arcade cards carry no emoji of their own.
            List<GameWidgetConfig> rows = new ArrayList<>();
            String problem = "";
            try {
                rows = GameWidgetPicker.family(WidgetApi.get(activity, "/api/arcade/family"));
            } catch (Exception e) {
                problem = e.getMessage() != null ? e.getMessage() : "Could not load Family Games";
            }
            final List<GameWidgetConfig> found = rows;
            final String message = problem;
            WidgetUpdater.onMain(() -> showGames(found, message));
        });
    }

    private void showGames(List<GameWidgetConfig> rows, String problem) {
        progress.setVisibility(View.GONE);
        if (rows.isEmpty()) {
            status.setText(problem.isEmpty()
                ? "No games found. Publish one on the Family Games shelf first."
                : problem);
            return;
        }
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
