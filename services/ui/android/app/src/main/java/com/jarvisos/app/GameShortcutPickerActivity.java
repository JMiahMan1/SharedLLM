package com.jarvisos.app;

import android.app.Activity;
import android.content.Intent;
import android.os.Bundle;
import android.view.Gravity;
import android.view.View;
import android.widget.Button;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.ScrollView;
import android.widget.TextView;

import androidx.core.content.pm.ShortcutManagerCompat;

import com.jarvisos.app.widgets.GameWidgetConfig;
import com.jarvisos.app.widgets.GameWidgetPicker;
import com.jarvisos.app.widgets.WidgetApi;
import com.jarvisos.app.widgets.WidgetUpdater;

import java.util.ArrayList;
import java.util.List;

/**
 * "Jarvis game" in the launcher's shortcuts picker (the CREATE_SHORTCUT
 * action): choose a game from the Family Games shelf and the launcher places
 * its art and name on the home screen. A tap opens that game in Jarvis.
 *
 * <p>The list is the same {@link GameWidgetPicker} the game widget uses, so
 * both pickers show exactly the games the SPA can open with {@code ?play=}.
 */
public class GameShortcutPickerActivity extends Activity {
    private LinearLayout list;
    private ProgressBar progress;
    private TextView status;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        setResult(Activity.RESULT_CANCELED);
        if (!Intent.ACTION_CREATE_SHORTCUT.equals(getIntent().getAction())) {
            finish();
            return;
        }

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
        sub.setText("Add the game's art and name to the home screen. One tap opens the game in Jarvis.");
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
        cancel.setOnClickListener(v -> finish());
        root.addView(cancel);

        setContentView(root);
        SystemBarPadding.apply(this, 0xFF0F172A);
        loadGames();
    }

    private void loadGames() {
        final GameShortcutPickerActivity activity = this;
        WidgetUpdater.onBackground(() -> {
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
                ? "No games found. Publish one on the Family Games shelf first." : problem);
            return;
        }
        for (GameWidgetConfig game : rows) {
            if (!GameShortcutIntent.valid(game.slug)) continue;
            list.addView(row(game));
        }
        if (list.getChildCount() == 0) {
            status.setText("No game on the shelf can be added to the home screen.");
        }
    }

    private LinearLayout row(GameWidgetConfig game) {
        String label = GameShortcutIntent.label(game.title, game.slug);
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setGravity(Gravity.CENTER_VERTICAL);
        row.setMinimumHeight(dp(64));
        row.setPadding(dp(12), dp(8), dp(12), dp(8));
        row.setBackgroundColor(0xFF1E293B);
        row.setClickable(true);
        row.setFocusable(true);
        row.setContentDescription(label);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        lp.setMargins(0, 0, 0, dp(8));
        row.setLayoutParams(lp);

        ImageView icon = new ImageView(this);
        icon.setLayoutParams(new LinearLayout.LayoutParams(dp(48), dp(48)));
        icon.setImageBitmap(GameIconArt.roundIcon(dp(48),
            GameShortcutIntent.colour(game), GameShortcutIntent.colourTo(game),
            game.emoji, "", label));
        icon.setContentDescription(label);
        row.addView(icon);

        TextView name = new TextView(this);
        name.setText(label);
        name.setTextColor(0xFFE2E8F0);
        name.setTextSize(16);
        name.setPadding(dp(14), 0, 0, 0);
        row.addView(name);

        row.setOnClickListener(v -> choose(game));
        return row;
    }

    private void choose(GameWidgetConfig game) {
        try {
            setResult(Activity.RESULT_OK, ShortcutManagerCompat.createShortcutResultIntent(
                this, GameShortcutIntent.shortcut(this, game)));
        } catch (Exception ignored) {
            // The launcher gets RESULT_CANCELED rather than a half-built shortcut.
            setResult(Activity.RESULT_CANCELED);
        }
        finish();
    }

    private int dp(int value) {
        return Math.round(value * getResources().getDisplayMetrics().density);
    }
}
