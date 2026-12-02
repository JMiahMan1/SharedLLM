package com.jarvisos.app.widgets;

import android.app.PendingIntent;
import android.appwidget.AppWidgetManager;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.net.Uri;
import android.os.Handler;
import android.os.Looper;
import android.widget.RemoteViews;
import com.jarvisos.app.MainActivity;
import com.jarvisos.app.PushNotifier;
import com.jarvisos.app.R;
import java.util.List;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/** Fetches gateway state and pushes RemoteViews to all registered widgets. */
public final class WidgetUpdater {
    public static final String ACTION_REFRESH = "com.jarvisos.app.widget.REFRESH";
    public static final String ACTION_TOGGLE = "com.jarvisos.app.widget.TOGGLE";
    public static final String ACTION_MEDIA = "com.jarvisos.app.widget.MEDIA";
    public static final String ACTION_CONFIRM_GARAGE = "com.jarvisos.app.widget.CONFIRM_GARAGE";
    public static final String ACTION_NOTE_CHECK = "com.jarvisos.app.widget.NOTE_CHECK";
    public static final String EXTRA_ENTITY = "entity_id";
    public static final String EXTRA_SERVICE = "service";
    public static final String EXTRA_COMMAND = "command";
    public static final String EXTRA_NOTE_PATH = "note_path";
    public static final String EXTRA_NOTE_TITLE = "note_title";
    public static final String EXTRA_NOTE_ITEM = "note_item";
    public static final float AWAY_THRESHOLD_M = 200f;
    public static final String GARAGE_HINT = "garage";

    private static final ExecutorService IO = Executors.newFixedThreadPool(2);
    private static final Handler MAIN = new Handler(Looper.getMainLooper());

    private WidgetUpdater() {}

    public static void requestAll(Context context) {
        request(context, DeviceButtonWidget.class);
        request(context, MetricWidget.class);
        request(context, MediaWidget.class);
        request(context, DashboardWidget.class);
        request(context, ActionButtonWidget.class);
        request(context, HealthWidget.class);
        request(context, HealthTodayWidget.class);
        request(context, VerseWidget.class);
        request(context, GamesWidget.class);
        request(context, GameWidget.class);
        request(context, GameIconWidget.class);
        request(context, SectionIconWidget.class);
        request(context, BibleWidget.class);
        request(context, ScreenTimeWidget.class);
        request(context, WeatherWidget.class);
        request(context, AgendaWidget.class);
        request(context, ChoresWidget.class);
        request(context, FamilyWidget.class);
        request(context, TimersWidget.class);
        request(context, NotesWidget.class);
        request(context, SingleNoteWidget.class);
    }

    public static void request(Context context, Class<?> cls) {
        AppWidgetManager mgr = AppWidgetManager.getInstance(context);
        int[] ids = mgr.getAppWidgetIds(new ComponentName(context, cls));
        if (ids == null || ids.length == 0) return;
        Intent intent = new Intent(context, cls);
        intent.setAction(AppWidgetManager.ACTION_APPWIDGET_UPDATE);
        intent.putExtra(AppWidgetManager.EXTRA_APPWIDGET_IDS, ids);
        context.sendBroadcast(intent);
    }

    public static PendingIntent refreshPendingIntent(Context context) {
        Intent i = new Intent(context, WidgetActionReceiver.class);
        i.setAction(ACTION_REFRESH);
        return PendingIntent.getBroadcast(context, 1001, i,
            PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
    }

    public static PendingIntent togglePendingIntent(Context context, String entityId, String service) {
        Intent i = new Intent(context, WidgetActionReceiver.class);
        i.setAction(ACTION_TOGGLE);
        i.putExtra(EXTRA_ENTITY, entityId);
        i.putExtra(EXTRA_SERVICE, service);
        return PendingIntent.getBroadcast(context, entityId.hashCode() ^ service.hashCode(), i,
            PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
    }

    public static PendingIntent mediaPendingIntent(Context context, String command, String entityId) {
        Intent i = new Intent(context, WidgetActionReceiver.class);
        i.setAction(ACTION_MEDIA);
        i.putExtra(EXTRA_COMMAND, command);
        i.putExtra(EXTRA_ENTITY, entityId);
        return PendingIntent.getBroadcast(context, 2000 + command.hashCode(), i,
            PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
    }

    public static PendingIntent openAppPendingIntent(Context context) {
        Intent i = new Intent(context, MainActivity.class);
        i.setFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TOP);
        i.setData(Uri.parse("jarvis://home"));
        return PendingIntent.getActivity(context, 3001, i,
            PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
    }

    /**
     * Open one note from the home screen.
     *
     * The tap starts MainActivity with the web path the SPA already handles
     * (`/notes?note=...`), so the widget never grows its own navigation stack.
     */
    public static PendingIntent openNotePendingIntent(Context context, String path, int row) {
        return openPathPendingIntent(context, "/notes?note=" + Uri.encode(path), 6010 + row);
    }

    /**
     * Open the app at a web path the SPA already routes (a notification tap
     * uses the same extra), so a widget never grows its own navigation.
     */
    public static PendingIntent openPathPendingIntent(Context context, String webPath, int requestCode) {
        Intent i = new Intent(context, MainActivity.class);
        i.setFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TOP);
        i.putExtra(PushNotifier.EXTRA_OPEN_PATH, webPath);
        return PendingIntent.getActivity(context, requestCode, i,
            PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
    }

    /** Open the app on a blank note, the widget's quick-add button. */
    public static PendingIntent composeNotePendingIntent(Context context) {
        return openPathPendingIntent(context, "/notes?new=1", 6001);
    }

    /**
     * Garage-opened-while-away confirmation.
     *
     * A dialog cannot be raised straight from a widget tap: the tap delivers a
     * broadcast, and background activity starts are blocked from a receiver, so
     * an AlertDialog there never reaches the screen. The tap therefore opens
     * the app itself (activity PendingIntent carries the user-gesture flag) and
     * MainActivity asks for the confirmation.
     */
    public static PendingIntent confirmGaragePendingIntent(Context context, String entityId, String service) {
        Intent i = new Intent(context, MainActivity.class);
        i.setFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TOP);
        i.setData(Uri.parse("jarvis://confirm-garage"));
        i.putExtra(EXTRA_ENTITY, entityId);
        i.putExtra(EXTRA_SERVICE, service);
        return PendingIntent.getActivity(context, 5000 + (entityId.hashCode() ^ service.hashCode()), i,
            PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
    }

    /** Re-open Action Button configure for an existing widget id. */
    public static PendingIntent configureActionButtonPendingIntent(Context context, int appWidgetId) {
        Intent i = new Intent(context, ConfigureActionButtonActivity.class);
        i.setAction(AppWidgetManager.ACTION_APPWIDGET_CONFIGURE);
        i.putExtra(AppWidgetManager.EXTRA_APPWIDGET_ID, appWidgetId);
        i.setFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TOP);
        return PendingIntent.getActivity(context, 4000 + appWidgetId, i,
            PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
    }

    public static void onBackground(Runnable r) {
        IO.execute(r);
    }

    public static void onMain(Runnable r) {
        MAIN.post(r);
    }

    public static void pushDeviceButton(Context context) {
        AppWidgetManager mgr = AppWidgetManager.getInstance(context);
        int[] ids = mgr.getAppWidgetIds(new ComponentName(context, DeviceButtonWidget.class));
        if (ids == null || ids.length == 0) return;
        onBackground(() -> {
            RemoteViews views = DeviceButtonWidget.build(context);
            onMain(() -> {
                for (int id : ids) mgr.updateAppWidget(id, views);
            });
        });
    }

    public static void pushMetric(Context context) {
        AppWidgetManager mgr = AppWidgetManager.getInstance(context);
        int[] ids = mgr.getAppWidgetIds(new ComponentName(context, MetricWidget.class));
        if (ids == null || ids.length == 0) return;
        onBackground(() -> {
            RemoteViews views = MetricWidget.build(context);
            onMain(() -> {
                for (int id : ids) mgr.updateAppWidget(id, views);
            });
        });
    }

    public static void pushMedia(Context context) {
        AppWidgetManager mgr = AppWidgetManager.getInstance(context);
        int[] ids = mgr.getAppWidgetIds(new ComponentName(context, MediaWidget.class));
        if (ids == null || ids.length == 0) return;
        onBackground(() -> {
            RemoteViews views = MediaWidget.build(context);
            onMain(() -> {
                for (int id : ids) mgr.updateAppWidget(id, views);
            });
        });
    }

    public static void pushDashboard(Context context) {
        AppWidgetManager mgr = AppWidgetManager.getInstance(context);
        int[] ids = mgr.getAppWidgetIds(new ComponentName(context, DashboardWidget.class));
        if (ids == null || ids.length == 0) return;
        final int[] widgetIds = ids;
        onBackground(() -> {
            final android.util.SparseArray<RemoteViews> out = new android.util.SparseArray<>();
            for (int id : widgetIds) {
                out.put(id, DashboardWidget.build(context, id));
            }
            onMain(() -> {
                for (int i = 0; i < out.size(); i++) {
                    mgr.updateAppWidget(out.keyAt(i), out.valueAt(i));
                }
            });
        });
    }

    /** Fitness/health home-screen widget (display only, no analysis). */
    public static void pushHealth(Context context) {
        AppWidgetManager mgr = AppWidgetManager.getInstance(context);
        int[] ids = mgr.getAppWidgetIds(new ComponentName(context, HealthWidget.class));
        if (ids == null || ids.length == 0) return;
        onBackground(() -> {
            RemoteViews views = HealthWidget.build(context);
            onMain(() -> {
                for (int id : ids) mgr.updateAppWidget(id, views);
            });
        });
    }

    /** Health today home-screen widget: steps, readiness, sleep, water (display only). */
    public static void pushHealthToday(Context context) {
        AppWidgetManager mgr = AppWidgetManager.getInstance(context);
        int[] ids = mgr.getAppWidgetIds(new ComponentName(context, HealthTodayWidget.class));
        if (ids == null || ids.length == 0) return;
        onBackground(() -> {
            RemoteViews views = HealthTodayWidget.build(context);
            onMain(() -> {
                for (int id : ids) mgr.updateAppWidget(id, views);
            });
        });
    }

    /** Family Games home-screen widget (the signed-in member's arcade card). */
    public static void pushGames(Context context) {
        AppWidgetManager mgr = AppWidgetManager.getInstance(context);
        int[] ids = mgr.getAppWidgetIds(new ComponentName(context, GamesWidget.class));
        if (ids == null || ids.length == 0) return;
        onBackground(() -> {
            RemoteViews views = GamesWidget.build(context);
            onMain(() -> {
                for (int id : ids) mgr.updateAppWidget(id, views);
            });
        });
    }

    /** Both provider entries share the same per-id game configuration and renderer. */
    public static void pushGameWidgets(Context context) {
        AppWidgetManager mgr = AppWidgetManager.getInstance(context);
        int[] cards = mgr.getAppWidgetIds(new ComponentName(context, GameWidget.class));
        int[] icons = mgr.getAppWidgetIds(new ComponentName(context, GameIconWidget.class));
        int[] ids = new int[(cards == null ? 0 : cards.length) + (icons == null ? 0 : icons.length)];
        if (cards != null) System.arraycopy(cards, 0, ids, 0, cards.length);
        if (icons != null) System.arraycopy(icons, 0, ids, cards == null ? 0 : cards.length, icons.length);
        pushGameIds(context, mgr, ids);
    }

    public static void pushGameWidget(Context context, int appWidgetId) {
        pushGameIds(context, AppWidgetManager.getInstance(context), new int[] {appWidgetId});
    }

    private static void pushGameIds(Context context, AppWidgetManager mgr, int[] ids) {
        if (ids.length == 0) return;
        onBackground(() -> {
            final android.util.SparseArray<RemoteViews> out = new android.util.SparseArray<>();
            for (int id : ids) out.put(id, GameWidget.build(context, id));
            onMain(() -> {
                for (int i = 0; i < out.size(); i++) {
                    mgr.updateAppWidget(out.keyAt(i), out.valueAt(i));
                }
            });
        });
    }

    /** Every 1x1 app icon widget, each with its own section's unread count. */
    public static void pushSectionWidgets(Context context) {
        AppWidgetManager mgr = AppWidgetManager.getInstance(context);
        int[] ids = mgr.getAppWidgetIds(new ComponentName(context, SectionIconWidget.class));
        if (ids == null || ids.length == 0) return;
        final int[] widgetIds = ids;
        onBackground(() -> {
            final android.util.SparseArray<RemoteViews> out = new android.util.SparseArray<>();
            for (int id : widgetIds) out.put(id, SectionIconWidget.build(context, id));
            onMain(() -> {
                for (int i = 0; i < out.size(); i++) {
                    mgr.updateAppWidget(out.keyAt(i), out.valueAt(i));
                }
            });
        });
    }

    /** Bible home-screen widget (own streak, today's quiz, memory verses due). */
    public static void pushBible(Context context) {
        AppWidgetManager mgr = AppWidgetManager.getInstance(context);
        int[] ids = mgr.getAppWidgetIds(new ComponentName(context, BibleWidget.class));
        if (ids == null || ids.length == 0) return;
        onBackground(() -> {
            RemoteViews views = BibleWidget.build(context);
            onMain(() -> {
                for (int id : ids) mgr.updateAppWidget(id, views);
            });
        });
    }

    public static void pushScreenTime(Context context) {
        AppWidgetManager mgr = AppWidgetManager.getInstance(context);
        int[] ids = mgr.getAppWidgetIds(new ComponentName(context, ScreenTimeWidget.class));
        if (ids == null || ids.length == 0) return;
        onBackground(() -> {
            RemoteViews views = ScreenTimeWidget.build(context);
            onMain(() -> {
                for (int id : ids) mgr.updateAppWidget(id, views);
            });
        });
    }

    public static void pushWeather(Context context) {
        AppWidgetManager mgr = AppWidgetManager.getInstance(context);
        int[] ids = mgr.getAppWidgetIds(new ComponentName(context, WeatherWidget.class));
        if (ids == null || ids.length == 0) return;
        onBackground(() -> {
            WeatherWidget.Snapshot snap = WeatherWidget.fetchSnapshot(context);
            if (android.os.Build.VERSION.SDK_INT >= android.os.Build.VERSION_CODES.S) {
                RemoteViews views = WeatherWidget.buildForOptions(context, snap, null);
                onMain(() -> {
                    for (int id : ids) mgr.updateAppWidget(id, views);
                });
            } else {
                java.util.List<RemoteViews> perId = new java.util.ArrayList<>(ids.length);
                for (int id : ids) {
                    perId.add(WeatherWidget.buildForOptions(context, snap, mgr.getAppWidgetOptions(id)));
                }
                onMain(() -> {
                    for (int i = 0; i < ids.length; i++) mgr.updateAppWidget(ids[i], perId.get(i));
                });
            }
        });
    }

    public static void pushAgenda(Context context) {
        AppWidgetManager mgr = AppWidgetManager.getInstance(context);
        int[] ids = mgr.getAppWidgetIds(new ComponentName(context, AgendaWidget.class));
        if (ids == null || ids.length == 0) return;
        onBackground(() -> {
            RemoteViews views = AgendaWidget.build(context);
            onMain(() -> {
                for (int id : ids) mgr.updateAppWidget(id, views);
            });
        });
    }

    public static void pushChores(Context context) {
        AppWidgetManager mgr = AppWidgetManager.getInstance(context);
        int[] ids = mgr.getAppWidgetIds(new ComponentName(context, ChoresWidget.class));
        if (ids == null || ids.length == 0) return;
        onBackground(() -> {
            RemoteViews views = ChoresWidget.build(context);
            onMain(() -> {
                for (int id : ids) mgr.updateAppWidget(id, views);
            });
        });
    }

    public static void pushFamily(Context context) {
        AppWidgetManager mgr = AppWidgetManager.getInstance(context);
        int[] ids = mgr.getAppWidgetIds(new ComponentName(context, FamilyWidget.class));
        if (ids == null || ids.length == 0) return;
        onBackground(() -> {
            RemoteViews views = FamilyWidget.build(context);
            onMain(() -> {
                for (int id : ids) mgr.updateAppWidget(id, views);
            });
        });
    }

    public static void pushTimers(Context context) {
        AppWidgetManager mgr = AppWidgetManager.getInstance(context);
        int[] ids = mgr.getAppWidgetIds(new ComponentName(context, TimersWidget.class));
        if (ids == null || ids.length == 0) return;
        onBackground(() -> {
            RemoteViews views = TimersWidget.build(context);
            onMain(() -> {
                for (int id : ids) mgr.updateAppWidget(id, views);
            });
        });
    }

    /** Verse-of-the-day home-screen widget (display only, one request). */
    public static void pushVerse(Context context) {
        AppWidgetManager mgr = AppWidgetManager.getInstance(context);
        int[] ids = mgr.getAppWidgetIds(new ComponentName(context, VerseWidget.class));
        if (ids == null || ids.length == 0) return;
        onBackground(() -> {
            RemoteViews views = VerseWidget.build(context);
            onMain(() -> {
                for (int id : ids) mgr.updateAppWidget(id, views);
            });
        });
    }

    /** Recent notes, with each row deep-linking into the Notes page. */
    public static void pushNotes(Context context) {
        AppWidgetManager mgr = AppWidgetManager.getInstance(context);
        int[] ids = mgr.getAppWidgetIds(new ComponentName(context, NotesWidget.class));
        if (ids == null || ids.length == 0) return;
        onBackground(() -> {
            RemoteViews views = NotesWidget.build(context);
            onMain(() -> {
                for (int id : ids) mgr.updateAppWidget(id, views);
            });
        });
    }

    /** Fixed single-action tap (entity + configured service). */
    public static PendingIntent actionPendingIntent(Context context, int appWidgetId,
        String entityId, String service) {
        Intent i = new Intent(context, WidgetActionReceiver.class);
        i.setAction(ACTION_TOGGLE);
        i.putExtra(EXTRA_ENTITY, entityId);
        i.putExtra(EXTRA_SERVICE, service);
        i.putExtra(AppWidgetManager.EXTRA_APPWIDGET_ID, appWidgetId);
        return PendingIntent.getBroadcast(context, 4000 + appWidgetId, i,
            PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
    }

    /** Each action button has its own config, so push per widget id. */
    public static void pushActionButtons(Context context) {
        AppWidgetManager mgr = AppWidgetManager.getInstance(context);
        int[] ids = mgr.getAppWidgetIds(new ComponentName(context, ActionButtonWidget.class));
        if (ids == null || ids.length == 0) return;
        final int[] widgetIds = ids;
        onBackground(() -> {
            final android.util.SparseArray<RemoteViews> out = new android.util.SparseArray<>();
            for (int id : widgetIds) {
                out.put(id, ActionButtonWidget.build(context, id));
            }
            onMain(() -> {
                for (int i = 0; i < out.size(); i++) {
                    mgr.updateAppWidget(out.keyAt(i), out.valueAt(i));
                }
            });
        });
    }

    /** Each single-note widget carries its own note, so push per widget id. */
    public static void pushSingleNote(Context context) {
        AppWidgetManager mgr = AppWidgetManager.getInstance(context);
        int[] ids = mgr.getAppWidgetIds(new ComponentName(context, SingleNoteWidget.class));
        if (ids == null || ids.length == 0) return;
        final int[] widgetIds = ids;
        onBackground(() -> {
            final android.util.SparseArray<RemoteViews> out = new android.util.SparseArray<>();
            for (int id : widgetIds) {
                out.put(id, SingleNoteWidget.build(context, id));
            }
            onMain(() -> {
                for (int i = 0; i < out.size(); i++) {
                    mgr.updateAppWidget(out.keyAt(i), out.valueAt(i));
                }
            });
        });
    }

    /** Tick one checklist item in a single-note widget, without opening the app. */
    public static PendingIntent noteCheckOffPendingIntent(Context context, int appWidgetId,
        String path, String title, String item) {
        Intent i = new Intent(context, WidgetActionReceiver.class);
        i.setAction(ACTION_NOTE_CHECK);
        i.putExtra(EXTRA_NOTE_PATH, path);
        i.putExtra(EXTRA_NOTE_TITLE, title);
        i.putExtra(EXTRA_NOTE_ITEM, item);
        i.putExtra(AppWidgetManager.EXTRA_APPWIDGET_ID, appWidgetId);
        return PendingIntent.getBroadcast(context, 7000 + appWidgetId * 31 + item.hashCode(), i,
            PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
    }

    /** Open the widget's note in the app, at the note the widget shows. */
    public static PendingIntent openSingleNotePendingIntent(Context context, int appWidgetId, String path) {
        return openPathPendingIntent(context, "/notes?note=" + Uri.encode(path), 6500 + appWidgetId);
    }

    /** Re-pick the game a single-game widget shows. */
    public static PendingIntent configureGameWidgetPendingIntent(Context context, int appWidgetId) {
        Intent i = new Intent(context, ConfigureGameWidgetActivity.class);
        i.setAction(AppWidgetManager.ACTION_APPWIDGET_CONFIGURE);
        i.putExtra(AppWidgetManager.EXTRA_APPWIDGET_ID, appWidgetId);
        i.setFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TOP);
        return PendingIntent.getActivity(context, 4700 + appWidgetId, i,
            PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
    }

    /** Re-pick the note a single-note widget shows. */
    public static PendingIntent configureSingleNotePendingIntent(Context context, int appWidgetId) {
        Intent i = new Intent(context, ConfigureSingleNoteActivity.class);
        i.setAction(AppWidgetManager.ACTION_APPWIDGET_CONFIGURE);
        i.putExtra(AppWidgetManager.EXTRA_APPWIDGET_ID, appWidgetId);
        i.setFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TOP);
        return PendingIntent.getActivity(context, 4500 + appWidgetId, i,
            PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
    }

    /** Re-pick the app a 1x1 section icon widget shows. */
    public static PendingIntent configureSectionWidgetPendingIntent(Context context, int appWidgetId) {
        Intent i = new Intent(context, ConfigureSectionWidgetActivity.class);
        i.setAction(AppWidgetManager.ACTION_APPWIDGET_CONFIGURE);
        i.putExtra(AppWidgetManager.EXTRA_APPWIDGET_ID, appWidgetId);
        i.setFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TOP);
        return PendingIntent.getActivity(context, 4900 + appWidgetId, i,
            PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
    }
}
