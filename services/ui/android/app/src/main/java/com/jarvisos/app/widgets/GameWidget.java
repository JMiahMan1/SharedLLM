package com.jarvisos.app.widgets;

import android.appwidget.AppWidgetManager;
import android.appwidget.AppWidgetProvider;
import android.content.Context;
import android.content.Intent;
import android.graphics.Bitmap;
import android.graphics.Color;
import android.os.Bundle;
import android.view.View;
import android.widget.RemoteViews;

import com.jarvisos.app.GameIconArt;
import com.jarvisos.app.R;
import com.jarvisos.app.ShortcutPaths;
import com.jarvisos.app.UnreadStore;

import java.util.Locale;

/** One chosen game, as a card or a resizable one-cell app icon. */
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
    public void onAppWidgetOptionsChanged(Context context, AppWidgetManager mgr,
                                          int appWidgetId, Bundle newOptions) {
        super.onAppWidgetOptionsChanged(context, mgr, appWidgetId, newOptions);
        WidgetUpdater.pushGameWidget(context, appWidgetId);
    }

    @Override
    public void onDeleted(Context context, int[] appWidgetIds) {
        super.onDeleted(context, appWidgetIds);
        if (appWidgetIds == null) return;
        for (int id : appWidgetIds) GameWidgetConfig.delete(context, id);
    }

    static RemoteViews build(Context context, int appWidgetId) {
        return buildForOptions(context, appWidgetId,
            AppWidgetManager.getInstance(context).getAppWidgetOptions(appWidgetId));
    }

    static RemoteViews buildForOptions(Context context, int appWidgetId, Bundle options) {
        int width = options == null ? 110 : options.getInt(AppWidgetManager.OPTION_APPWIDGET_MIN_WIDTH, 110);
        int height = options == null ? 110 : options.getInt(AppWidgetManager.OPTION_APPWIDGET_MIN_HEIGHT, 110);
        boolean compact = GameWidgetFit.compact(width, height);
        RemoteViews views = new RemoteViews(context.getPackageName(),
            compact ? R.layout.widget_game_compact : R.layout.widget_game);
        GameWidgetConfig config = GameWidgetConfig.load(context, appWidgetId);
        String title = config == null ? "Choose a game" : config.displayTitle();
        int colour = colour(config == null ? "" : config.colour, 0xff6d28d9);
        int colourTo = colour(config == null ? "" : config.colourTo, GameIconArt.gradientEnd(colour));
        Bitmap art = GameIconArt.bitmap(192, GameIconArt.safeSize(192), colour, colourTo,
            config == null ? "🎮" : config.emoji, "", title);
        views.setImageViewBitmap(R.id.game_art, art);
        WidgetStyle st = WidgetStyle.of(context);

        if (compact) {
            st.card(views, R.id.game_root);
            st.text(views, R.id.game_compact_label, st.text);
            views.setTextViewText(R.id.game_compact_label, title);
            views.setOnClickPendingIntent(R.id.game_root, config == null
                ? WidgetUpdater.configureGameWidgetPendingIntent(context, appWidgetId)
                : WidgetUpdater.openPathPendingIntent(context, GameWidgetPaths.path(config.slug), 8000 + appWidgetId));
            views.setContentDescription(R.id.game_root, config == null ? title : "Play " + title);
            int count = config == null ? 0 : UnreadStore.count(context, ShortcutPaths.gameId(config.slug));
            String badge = UnreadStore.label(count);
            if (badge.isEmpty()) {
                views.setViewVisibility(R.id.game_badge, View.GONE);
            } else {
                views.setViewVisibility(R.id.game_badge, View.VISIBLE);
                views.setTextViewText(R.id.game_badge, badge);
            }
            return views;
        }

        st.header(views, R.id.game_root, R.id.game_icon, R.id.game_title, 0, st.fourth);
        st.icon(views, R.id.game_configure, st.faint);
        st.text(views, R.id.game_title, st.text);
        st.text(views, R.id.game_hint, st.faint);
        views.setOnClickPendingIntent(R.id.game_configure,
            WidgetUpdater.configureGameWidgetPendingIntent(context, appWidgetId));
        views.setTextViewText(R.id.game_title, config == null ? "CHOOSE A GAME" : title.toUpperCase(Locale.ROOT));
        views.setTextViewText(R.id.game_hint, config == null ? "Tap to pick a game" : "Tap to play");
        views.setOnClickPendingIntent(R.id.game_root, config == null
            ? WidgetUpdater.configureGameWidgetPendingIntent(context, appWidgetId)
            : WidgetUpdater.openPathPendingIntent(context, GameWidgetPaths.path(config.slug), 8000 + appWidgetId));
        views.setContentDescription(R.id.game_root, config == null ? title : "Play " + title);
        return views;
    }

    private static int colour(String value, int fallback) {
        if (value != null && value.matches("#[0-9a-fA-F]{6}")) {
            return Color.parseColor(value);
        }
        return fallback;
    }
}
