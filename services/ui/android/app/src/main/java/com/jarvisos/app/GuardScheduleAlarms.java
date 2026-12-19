package com.jarvisos.app;

import android.app.AlarmManager;
import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import android.os.Build;
import android.util.Log;

/**
 * Keeps the offline schedule exact: an AlarmManager wake at the next schedule
 * change - a bedtime or school window starting or ending - so the phone
 * enforces the boundary at the minute it matters, even dozing and with no
 * server to answer. The accessibility guard's per-minute tick is the primary
 * mechanism; this is the doze-safe backstop and the thing a reboot, an app
 * update, or a clock/time-zone change clears and this puts back.
 *
 * <p>Exact alarms where permitted ({@code SCHEDULE_EXACT_ALARM} on Android 12+),
 * an inexact idle-safe wake otherwise - the same ladder
 * {@link BelovedReminderReceiver} climbs. Either way the wake only re-runs the
 * evaluation and enforcement; a missed or late wake costs at most the next
 * tick's minute, never a wrong decision.
 */
final class GuardScheduleAlarms {

    /** Fired at a schedule boundary: re-evaluate, enforce, and arm the next change. */
    static final String ACTION_CHANGE = "com.jarvisos.app.guard.SCHEDULE_CHANGE";
    private static final String TAG = "GuardScheduleAlarms";
    /** Never arm further out than this; the minute tick covers the rest. */
    private static final long MAX_LOOKAHEAD_MS = 48L * 3600 * 1000;

    private GuardScheduleAlarms() {}

    /**
     * Re-arm the next-change alarm from the cached snapshot. Cancels any
     * earlier alarm first, so a changed schedule (a new snapshot, a clock
     * jump) never leaves a stale wake behind. No-op when there is no usable
     * snapshot or no change within the lookahead.
     */
    static void reschedule(Context context) {
        Context app = context.getApplicationContext();
        AlarmManager am = (AlarmManager) app.getSystemService(Context.ALARM_SERVICE);
        if (am == null) return;
        PendingIntent pi = pending(app);
        am.cancel(pi);
        GuardSchedule.Snapshot snap = GuardApi.scheduleSnapshot(app);
        if (snap == null) return;
        long rawNow = System.currentTimeMillis();
        long offset = GuardApi.clockOffsetMs(app);
        GuardSchedule.State st = GuardSchedule.evaluate(
                snap, rawNow, offset, java.time.ZoneId.systemDefault());
        if (st.nextChangeMs <= 0L) return;
        // nextChangeMs is in corrected server time; AlarmManager's RTC clock
        // is the raw device clock, so subtract the same correction.
        long at = st.nextChangeMs - offset;
        if (at <= rawNow || at > rawNow + MAX_LOOKAHEAD_MS) return;
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S && am.canScheduleExactAlarms()) {
                am.setExactAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, at, pi);
            } else {
                // M+ is the floor (minSdk 28): an inexact but idle-safe wake.
                am.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, at, pi);
            }
        } catch (SecurityException e) {
            // Exact alarms refused: the inexact wake still beats waiting for the screen.
            try {
                am.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, at, pi);
            } catch (RuntimeException ignored) {
                Log.w(TAG, "could not arm the schedule alarm", ignored);
            }
        }
    }

    private static PendingIntent pending(Context app) {
        Intent i = new Intent(app, GuardScheduleReceiver.class).setAction(ACTION_CHANGE);
        return PendingIntent.getBroadcast(app, 0x5CED, i,
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
    }
}