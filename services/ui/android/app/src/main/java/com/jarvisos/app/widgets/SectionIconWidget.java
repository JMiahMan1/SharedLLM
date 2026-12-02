package com.jarvisos.app.widgets;

import android.appwidget.AppWidgetManager;
import android.appwidget.AppWidgetProvider;
import android.content.Context;
import android.content.Intent;
import android.view.View;
import android.widget.RemoteViews;

import com.jarvisos.app.AppSections;
import com.jarvisos.app.R;
import com.jarvisos.app.UnreadStore;

/**
 * A 1x1 app icon with its own unread count in the top-right corner, hidden at
 * zero. Every launcher can show this, including ones that badge only the whole
 * Jarvis package rather than each shortcut.
 */
public class SectionIconWidget extends AppWidgetProvider {

    @Override
    public void onUpdate(Context context, AppWidgetManager mgr, int[] ids) {
        WidgetUpdater.pushSectionWidgets(context);
    }

    @Override
    public void onReceive(Context context, Intent intent) {
        super.onReceive(context, intent);
        if (AppWidgetManager.ACTION_APPWIDGET_UPDATE.equals(intent.getAction())) {
            WidgetUpdater.pushSectionWidgets(context);
        }
    }

    @Override
    public void onDeleted(Context context, int[] appWidgetIds) {
        super.onDeleted(context, appWidgetIds);
        if (appWidgetIds == null) return;
        for (int id : appWidgetIds) SectionWidgetConfig.delete(context, id);
    }

    static RemoteViews build(Context context, int appWidgetId) {
        RemoteViews views = new RemoteViews(context.getPackageName(), R.layout.widget_section_icon);
        WidgetStyle st = WidgetStyle.of(context);
        st.card(views, R.id.section_root);
        st.text(views, R.id.section_label, st.text);
        AppSections.Section section = AppSections.byId(SectionWidgetConfig.load(context, appWidgetId));
        if (section == null) {
            views.setImageViewResource(R.id.section_icon, R.drawable.mi_bolt);
            views.setTextViewText(R.id.section_label, "Choose an app");
            views.setViewVisibility(R.id.section_badge, View.GONE);
            views.setOnClickPendingIntent(R.id.section_root,
                WidgetUpdater.configureSectionWidgetPendingIntent(context, appWidgetId));
            views.setContentDescription(R.id.section_root, "Choose an app");
            return views;
        }
        int icon = context.getResources().getIdentifier(
            section.iconName(), "mipmap", context.getPackageName());
        views.setImageViewResource(R.id.section_icon, icon == 0 ? R.drawable.mi_bolt : icon);
        views.setTextViewText(R.id.section_label, section.label);
        int count = UnreadStore.count(context, section.shortcutId());
        String badge = UnreadStore.label(count);
        if (badge.isEmpty()) {
            views.setViewVisibility(R.id.section_badge, View.GONE);
        } else {
            views.setViewVisibility(R.id.section_badge, View.VISIBLE);
            views.setTextViewText(R.id.section_badge, badge);
        }
        views.setOnClickPendingIntent(R.id.section_root,
            WidgetUpdater.openPathPendingIntent(context, section.route, 9000 + appWidgetId));
        views.setContentDescription(R.id.section_root, count > 0
            ? section.label + ", " + count + " unread" : section.label);
        return views;
    }
}
