package com.jarvisos.app.widgets;

import android.content.Context;

/** One chosen section saved for a 1x1 home-screen icon widget. */
public final class SectionWidgetConfig {
    private static final String PREFS = "jarvis_section_widgets";

    private SectionWidgetConfig() {}

    static String load(Context context, int appWidgetId) {
        return context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
            .getString("w_" + appWidgetId, "");
    }

    static void save(Context context, int appWidgetId, String sectionId) {
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit()
            .putString("w_" + appWidgetId, sectionId).apply();
    }

    static void delete(Context context, int appWidgetId) {
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit()
            .remove("w_" + appWidgetId).apply();
    }
}
