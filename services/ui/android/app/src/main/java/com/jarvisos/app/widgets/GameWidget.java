package com.jarvisos.app.widgets;

import android.appwidget.AppWidgetManager;
import android.appwidget.AppWidgetProvider;
import android.content.Context;
import android.content.Intent;
import android.widget.RemoteViews;
import com.jarvisos.app.R;
import java.util.Locale;

/**
 * One chosen game on the home screen.
 *
 * <p>The widget is configured with a game from the Family Games shelf and
 * opens it straight away through the same web path a notification tap uses.
 * Users can add one widget per game; each keeps its own choice.
 */
public class GameWidget extends AppWidgetProvider {

    @Override
    public void onUpdate(Context context, AppWidgetManager mgr, int[] ids) {
        WidgetUpdater.pushGameWidgets(context);
        WidgetAlarm.schedule(context);
    }

    @Override
    public void onReceive(Context context, Intent intent) {
        super.onReceive(context, intent);
        if (AppWidgetManager.ACTION_APPWIDGET_UPDATE.equals(intent.getAction())) {
            WidgetUpdater.pushGameWidgets(context);
        }
    }

    @Override
    public void onDeleted(Context context, int[] appWidgetIds) {
        super.onDeleted(context, appWidgetIds);
        if (appWidgetIds == null) return;
        for (int id : appWidgetIds) GameWidgetConfig.delete(context, id);
    }

    static RemoteViews build(Context context, int appWidgetId) {
        RemoteViews views = new RemoteViews(context.getPackageName(), R.layout.widget_game);
        WidgetStyle st = WidgetStyle.of(context);
        st.header(views, R.id.game_root, R.id.game_icon, R.id.game_title, 0, st.fourth);
        st.icon(views, R.id.game_configure, st.faint);
        st.text(views, R.id.game_title, st.text);
        st.text(views, R.id.game_emoji, st.text);
        st.text(views, R.id.game_hint, st.faint);
        views.setOnClickPendingIntent(R.id.game_configure,
            WidgetUpdater.configureGameWidgetPendingIntent(context, appWidgetId));

        GameWidgetConfig config = GameWidgetConfig.load(context, appWidgetId);
        if (config == null) {
            views.setTextViewText(R.id.game_title, "CHOOSE A GAME");
            views.setTextViewText(R.id.game_emoji, "🎮");
            views.setTextViewText(R.id.game_hint, "Tap to pick a game");
            views.setOnClickPendingIntent(R.id.game_root,
                WidgetUpdater.configureGameWidgetPendingIntent(context, appWidgetId));
            return views;
        }

        String title = config.displayTitle();
        views.setTextViewText(R.id.game_title, title.toUpperCase(Locale.ROOT));
        views.setTextViewText(R.id.game_emoji, icon(config));
        views.setTextViewText(R.id.game_hint, "Tap to play");
        views.setOnClickPendingIntent(R.id.game_root,
            WidgetUpdater.openPathPendingIntent(context, GameWidgetPaths.path(config.slug), 8000 + appWidgetId));
        views.setContentDescription(R.id.game_root, "Play " + title);
        return views;
    }

    /** The game's emoji, or its initial when the shelf has no emoji. */
    static String icon(GameWidgetConfig config) {
        String emoji = config.emoji == null ? "" : config.emoji.trim();
        if (!emoji.isEmpty()) return emoji;
        String title = config.displayTitle().trim();
        if (title.isEmpty()) return "🎮";
        return title.substring(0, 1).toUpperCase(Locale.ROOT);
    }
}
