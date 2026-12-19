package com.jarvisos.app;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.util.Log;

/**
 * What happens at a timer's moment, and whenever the device clock moves.
 *
 * <p>A fire wake ({@link LocalTimerAlarms#ACTION_FIRE}) rings the timer when
 * the device cannot reach the server - offline, the device is the only voice
 * left, so it rings until somebody stops, snoozes or adds a minute. Online,
 * the server's own firing notice already rings the phone (alarms and
 * phone-targeted timers) or notifies (everything else), so the local copy is
 * only marked done: ringing twice would be a regression.
 *
 * <p>Time and time-zone changes re-arm every schedule: the moments were
 * computed against the old clock, and an alarm left at the old instant is
 * either early, late or gone. A reboot is covered by {@link BootReceiver}.
 */
public class LocalTimerReceiver extends BroadcastReceiver {
    private static final String TAG = "LocalTimerReceiver";

    @Override
    public void onReceive(Context context, Intent intent) {
        if (intent == null || intent.getAction() == null) return;
        Context app = context.getApplicationContext();
        String action = intent.getAction();
        if (LocalTimerAlarms.ACTION_FIRE.equals(action)) {
            onFire(app, intent.getStringExtra(LocalTimerAlarms.EXTRA_TIMER_ID));
        } else if (Intent.ACTION_TIME_CHANGED.equals(action)
                || Intent.ACTION_TIMEZONE_CHANGED.equals(action)) {
            GuardApi.invalidateClockOffset(app);
            LocalTimerAlarms.reschedule(app);
        }
    }

    private void onFire(Context app, String timerId) {
        try {
            if (timerId == null || timerId.isEmpty()) return;
            LocalTimerRules.Record r = LocalTimerRules.parse(LocalTimerStore.get(app, timerId));
            if (r == null || !LocalTimerRules.STATUS_ACTIVE.equals(r.status)) {
                // Cancelled, paused, already done, or gone from the store:
                // re-arm whatever is left and move on.
                LocalTimerAlarms.reschedule(app);
                return;
            }
            if (timerId.equals(LocalTimerStore.ringing(app))) {
                if (LocalAlarmRingService.isRunning()) return; // already ringing
                // The persisted id outlived the service (process death, forced
                // stop): clear the stale marker and ring this timer again.
                LocalTimerStore.setRinging(app, "");
            }
            boolean online = LocalTimerStore.serverReachable(app);
            if (LocalTimerRules.ringLocally(r, online)) {
                LocalTimerStore.setRinging(app, timerId);
                if (!LocalAlarmRingService.start(app, timerId)) {
                    // The ring service could not start (background restrictions):
                    // never drop the alarm silently - the find-phone ringer is
                    // the fallback, and a logged notice is the last resort.
                    Log.w(TAG, "ring service could not start for " + timerId + "; falling back");
                    FindPhoneService.startAlarm(app, r.title.isEmpty() ? "Alarm" : r.title,
                            r.title.isEmpty() ? "" : r.title);
                    LocalTimerStore.setRinging(app, "");
                }
            } else {
                // Online: the server announces this firing; the local copy is done.
                LocalTimerStore.markFired(app, timerId);
            }
            LocalTimerAlarms.reschedule(app);
        } catch (Exception e) {
            // One bad timer must not break the others or the clock handling.
            Log.w(TAG, "could not fire timer " + timerId + ": " + e.getMessage());
            try {
                LocalTimerAlarms.reschedule(app.getApplicationContext());
            } catch (Exception ignored) {
            }
        }
    }
}