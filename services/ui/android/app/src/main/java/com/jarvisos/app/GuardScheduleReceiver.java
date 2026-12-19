package com.jarvisos.app;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

/**
 * The offline schedule's exact-change wake ({@link GuardScheduleAlarms}) and
 * the clock/time-zone changes that invalidate it. A window boundary re-runs
 * the status read and the enforcement decision at the minute it matters; a
 * clock or zone change re-arms the next boundary from the cached snapshot.
 * Reboots and app updates come through {@link BootReceiver} instead.
 */
public class GuardScheduleReceiver extends BroadcastReceiver {
    @Override
    public void onReceive(Context context, Intent intent) {
        if (intent == null || intent.getAction() == null) return;
        Context app = context.getApplicationContext();
        String action = intent.getAction();
        if (GuardScheduleAlarms.ACTION_CHANGE.equals(action)) {
            // A window boundary: re-read the status when the server is there,
            // and let the guard service apply the lock/unlock now.
            GuardService.refreshNow();
        } else if (Intent.ACTION_TIME_CHANGED.equals(action)
                || Intent.ACTION_TIMEZONE_CHANGED.equals(action)) {
            // The old clock correction was measured against the old clock/zone.
            GuardApi.invalidateClockOffset(app);
        }
        // Any wake (or a clock/zone change) can leave the armed alarm stale or
        // gone: re-arm from the cached snapshot. Idempotent, and cheap.
        GuardScheduleAlarms.reschedule(app);
    }
}