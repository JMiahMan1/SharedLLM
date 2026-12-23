package com.jarvisos.app;

import android.app.AlarmManager;
import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.net.Uri;
import android.os.Build;
import android.util.Log;
import org.json.JSONArray;

/**
 * Arms the device's local timer schedule with AlarmManager: one wake per
 * active record at its moment, so a timer or alarm rings on the device clock
 * even when the hub, the network or the server is gone (docs/PUSH.md).
 *
 * <p>Exact alarms where permitted ({@code SCHEDULE_EXACT_ALARM} on Android
 * 12+, declared in the manifest), an inexact idle-safe wake otherwise - the
 * same ladder {@link GuardScheduleAlarms} and {@link BelovedReminderReceiver}
 * climb. Re-armed on every sync record, after a reboot or app update
 * ({@link BootReceiver}), and on clock or time-zone changes
 * ({@link LocalTimerReceiver}); the armed ids are kept in prefs so the
 * previous round's wakes are always cancelled first and a changed or
 * cancelled timer never leaves a stale ring behind.
 *
 * <p>A timer whose moment passed while the device was off rings at once when
 * it is within {@link LocalTimerRules#MISSED_GRACE_MS}; older than that it is
 * marked missed (logged, kept in the record) rather than ringing hours late.
 */
final class LocalTimerAlarms {

    /** Fired at a timer's moment: ring if the server cannot, else mark done. */
    static final String ACTION_FIRE = "com.jarvisos.app.timers.FIRE";
    static final String EXTRA_TIMER_ID = "timer_id";
    private static final String TAG = "LocalTimerAlarms";
    /** The ids armed last time, so the next reschedule cancels exactly them. */
    private static final String KEY_ARMED = "timer_armed_ids";
    private static final String PREFS = "local_timers";
    /** Serializes cancel-plan-arm so concurrent reschedules cannot leave stale wakes or lose armed ids. */
    private static final Object LOCK = new Object();

    private LocalTimerAlarms() {}

    /**
     * Cancel every wake from the last round and arm one per active record
     * that is due (or just past due, within the grace window). Marks the
     * long-past-due ones missed. Also retries queued stop/snooze callbacks,
     * which is why this runs on every sync record and clock event.
     */
    static void reschedule(Context context) {
        Context app = context.getApplicationContext();
        // Queued stop/snooze callbacks go out here, off the caller's
        // thread: reschedule runs from receivers and the main thread.
        try {
            new Thread(() -> LocalTimerStore.retryPendingSync(app), "timer-sync").start();
        } catch (Exception e) {
            Log.w(TAG, "could not start timer callback retry: " + e.getMessage());
        }
        rearm(app);
    }

    /** Cancel and re-arm from the stored records without triggering a callback retry. */
    static void rearm(Context context) {
        Context app = context.getApplicationContext();
        synchronized (LOCK) {
            try {
                cancelArmedLocked(app);
                LocalTimerRules.Plan plan = LocalTimerRules.plan(
                        LocalTimerStore.recordsJson(app), System.currentTimeMillis());
                LocalTimerStore.markMissed(app, plan.missIds);
                AlarmManager am = (AlarmManager) app.getSystemService(Context.ALARM_SERVICE);
                if (am == null) {
                    Log.w(TAG, "no AlarmManager; timer alarms stay disarmed");
                    return;
                }
                JSONArray armed = new JSONArray();
                for (int i = 0; i < plan.size(); i++) {
                    String id = plan.armIds.get(i);
                    long at = plan.armAtMs.get(i);
                    try {
                        LocalTimerRules.Record r = LocalTimerRules.parse(LocalTimerStore.get(app, id));
                        arm(am, app, id, at, r != null && r.ringsPhone);
                        armed.put(id);
                    } catch (Exception e) {
                        // One bad timer must not leave the rest disarmed.
                        Log.w(TAG, "could not arm timer " + id + ": " + e.getMessage());
                    }
                }
                prefs(app).edit().putString(KEY_ARMED, armed.toString()).apply();
            } catch (Exception e) {
                Log.w(TAG, "could not reschedule timer alarms: " + e.getMessage());
            }
        }
    }

    /** Cancel every armed wake (used on sign-out / account switch after clearing the store). */
    static void cancelAll(Context context) {
        Context app = context.getApplicationContext();
        synchronized (LOCK) {
            cancelArmedLocked(app);
            prefs(app).edit().remove(KEY_ARMED).apply();
        }
    }

    private static void arm(AlarmManager am, Context app, String timerId, long at, boolean ringsPhone) {
        PendingIntent pi = fireIntent(app, timerId);
        try {
            boolean exact = Build.VERSION.SDK_INT < Build.VERSION_CODES.S || am.canScheduleExactAlarms();
            if (exact && ringsPhone) {
                // Like the phone's own clock app: on time in any power saving, with the alarm
                // sign in the status bar, which opens Jarvis.
                PendingIntent show = PendingIntent.getActivity(app, 0, new Intent(app, MainActivity.class),
                        PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
                am.setAlarmClock(new AlarmManager.AlarmClockInfo(at, show), pi);
            } else if (exact) {
                am.setExactAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, at, pi);
            } else {
                // Inexact but idle-safe: minutes late at worst, still audible.
                am.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, at, pi);
            }
        } catch (SecurityException e) {
            // Exact alarms refused: the inexact idle-safe wake still rings.
            try {
                am.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, at, pi);
            } catch (RuntimeException ignored) {
                Log.w(TAG, "could not arm timer " + timerId, ignored);
            }
        }
    }

    private static PendingIntent fireIntent(Context app, String timerId) {
        Intent i = new Intent(app, LocalTimerReceiver.class)
                .setAction(ACTION_FIRE)
                .setData(Uri.parse("jarvis-local-timer:" + timerId))
                .putExtra(EXTRA_TIMER_ID, timerId);
        // The data URI makes every timer its own PendingIntent identity.
        return PendingIntent.getBroadcast(app, 0, i,
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
    }

    private static void cancelArmedLocked(Context app) {
        AlarmManager am = (AlarmManager) app.getSystemService(Context.ALARM_SERVICE);
        if (am == null) return;
        JSONArray armed;
        try {
            armed = new JSONArray(prefs(app).getString(KEY_ARMED, "[]"));
        } catch (Exception e) {
            return;
        }
        for (int i = 0; i < armed.length(); i++) {
            String id = armed.optString(i);
            if (id.isEmpty()) continue;
            try {
                am.cancel(fireIntent(app, id));
            } catch (Exception ignored) {
                // Already gone.
            }
        }
    }

    private static SharedPreferences prefs(Context app) {
        return app.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
    }
}
