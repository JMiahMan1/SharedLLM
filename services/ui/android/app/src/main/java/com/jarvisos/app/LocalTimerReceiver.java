package com.jarvisos.app;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.util.Log;
import org.json.JSONObject;

/**
 * What happens at a timer's moment, and whenever the device clock moves.
 *
 * <p>A fire wake ({@link LocalTimerAlarms#ACTION_FIRE}) rings an alarm, or a timer set
 * for this phone, whether or not the server can be reached: the phone's own clock is
 * never late. The server's notice of the same ring adds nothing ({@link AlarmRings}).
 * Any other timer rings here only while the server cannot announce it.
 *
 * <p>Time and time-zone changes re-arm every schedule: the moments were
 * computed against the old clock, and an alarm left at the old instant is
 * either early, late or gone. A reboot is covered by {@link BootReceiver}.
 */
public class LocalTimerReceiver extends BroadcastReceiver {
    private static final String TAG = "LocalTimerReceiver";
    /** A button on a ringing alarm's notification. */
    static final String ACTION_ANSWER = "com.jarvisos.app.timers.ANSWER";
    static final String EXTRA_RING = "ring";
    static final String EXTRA_ANSWER = "answer";

    @Override
    public void onReceive(Context context, Intent intent) {
        if (intent == null || intent.getAction() == null) return;
        Context app = context.getApplicationContext();
        String action = intent.getAction();
        if (LocalTimerAlarms.ACTION_FIRE.equals(action)) {
            onFire(app, intent.getStringExtra(LocalTimerAlarms.EXTRA_TIMER_ID));
        } else if (ACTION_ANSWER.equals(action)) {
            AlarmRings.answer(app, intent.getStringExtra(EXTRA_RING), intent.getStringExtra(EXTRA_ANSWER));
        } else if (Intent.ACTION_TIME_CHANGED.equals(action)
                || Intent.ACTION_TIMEZONE_CHANGED.equals(action)) {
            GuardApi.invalidateClockOffset(app);
            LocalTimerAlarms.reschedule(app);
        }
    }

    /** The ring a stored record starts. A snoozed copy still answers for the server's timer. */
    static AlarmRings.Ring ring(LocalTimerRules.Record r, String json) throws org.json.JSONException {
        JSONObject o = new JSONObject(json);
        JSONObject again = o.optJSONObject("again");
        if (again == null) {
            again = new JSONObject();
            for (String field : new String[] {"title", "target_device", "target_devices", "emoji", "sound"}) {
                if (o.has(field) && !o.isNull(field)) again.put(field, o.get(field));
            }
            if ("household".equals(r.scope)) again.put("scope", "household");
        }
        String title = r.emoji == null || r.title.startsWith(r.emoji) ? r.title : (r.emoji + " " + r.title).trim();
        return new AlarmRings.Ring(r.timerId, r.expiresAt, o.optString("ring_timer_id", r.timerId),
                o.optString("ring_occurrence", r.expiresAt), title, r.type, r.snoozeMinutes, again,
                System.currentTimeMillis());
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
            if (LocalTimerRules.ringLocally(r, LocalTimerStore.serverReachable(app))) {
                AlarmRings.offer(app, ring(r, LocalTimerStore.get(app, timerId)));
            }
            // From here the ring list knows it; the record must not fire a second time.
            LocalTimerStore.markFired(app, timerId);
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