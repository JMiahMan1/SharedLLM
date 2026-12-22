package com.jarvisos.app;

import android.content.Context;
import android.content.SharedPreferences;
import android.os.Handler;
import android.os.Looper;
import android.util.Log;
import java.util.ArrayList;
import java.util.List;
import org.json.JSONArray;
import org.json.JSONObject;

/**
 * The timers and alarms ringing on this phone, oldest first, and the ones already
 * answered. This saved list is the only place that says what rings: the device's own
 * alarm, the server's notice and the open page all {@link #offer} the same ring and get
 * one; the notification, the lock-screen page, another device's Stop and the app all take
 * it off the list again. {@link LocalAlarmRingService} sounds the first entry and
 * {@link AlarmRingActivity} shows it, so both also know what to do after Android has
 * ended and restarted the process.
 *
 * <p>A ring is one timer at one moment. Answering today's ring of a repeating alarm says
 * nothing about tomorrow's, and a notice that arrives after Stop stays quiet.
 */
final class AlarmRings {
    static final String STOP = "timer_stop";
    static final String SNOOZE = "timer_snooze";
    static final String ADD_MINUTE = "timer_add_minute";
    static final int DEFAULT_SNOOZE_MINUTES = 9;

    private static final String TAG = "AlarmRings";
    private static final String KEY_RINGS = "alarm_rings";
    private static final String KEY_ANSWERED = "alarm_rings_answered";
    private static final int ANSWERED_KEPT = 100;
    /** A ring left over from a phone that was switched off mid-ring does not start again hours later. */
    static final long STALE_MS = 60 * 60_000L;
    private static final Object LOCK = new Object();

    /** One ring, with everything its buttons need even if the timer has changed since. */
    static final class Ring {
        /** Names this ring on the phone: the local timer id and its moment. */
        final String key;
        /** The server's timer id and the moment it knows this ring by. */
        final String timerId;
        final String occurrence;
        final String title;
        final String type;
        final int snoozeMinutes;
        /** What Snooze and +1 min send, as the notice's own buttons do. */
        final JSONObject again;
        final long startedAt;

        Ring(String localId, String momentText, String timerId, String occurrence, String title, String type,
             int snoozeMinutes, JSONObject again, long startedAt) {
            this.key = key(localId, momentText);
            this.timerId = timerId;
            this.occurrence = occurrence;
            this.title = title;
            this.type = type;
            this.snoozeMinutes = snoozeMinutes >= 1 && snoozeMinutes <= 120 ? snoozeMinutes : DEFAULT_SNOOZE_MINUTES;
            this.again = again;
            this.startedAt = startedAt;
        }

        private Ring(JSONObject o) {
            key = o.optString("key");
            timerId = o.optString("timer_id");
            occurrence = o.optString("occurrence");
            title = o.optString("title");
            type = o.optString("type");
            snoozeMinutes = o.optInt("snooze_minutes", DEFAULT_SNOOZE_MINUTES);
            JSONObject a = o.optJSONObject("again");
            again = a == null ? new JSONObject() : a;
            startedAt = o.optLong("started_at");
        }

        private JSONObject json() throws org.json.JSONException {
            return new JSONObject().put("key", key).put("timer_id", timerId).put("occurrence", occurrence)
                    .put("title", title).put("type", type).put("snooze_minutes", snoozeMinutes)
                    .put("again", again).put("started_at", startedAt);
        }

        boolean isAlarm() {
            return "alarm".equals(type);
        }
    }

    private AlarmRings() {}

    /** The same moment has one key, however the server or the phone wrote it. */
    static String key(String timerId, String occurrence) {
        return timerId + ":" + LocalTimerRules.dueMsFromIso(occurrence);
    }

    /**
     * Ring this, unless it already rings or was answered. Returns whether it rings.
     */
    static boolean offer(Context context, Ring ring) {
        synchronized (LOCK) {
            if (answered(context).contains(ring.key)) return false;
            List<Ring> rings = read(context);
            if (!LocalAlarmRingService.isRunning()) {
                rings.removeIf(r -> ring.startedAt - r.startedAt > STALE_MS);
            }
            boolean known = false;
            for (int i = 0; i < rings.size(); i++) {
                Ring r = rings.get(i);
                if (!r.key.equals(ring.key)) continue;
                known = true;
                // The server's notice knows more about the timer than the phone's record.
                if (ring.again.length() > r.again.length()) rings.set(i, ring);
            }
            if (!known) rings.add(ring);
            write(context, rings);
        }
        refresh(context);
        return true;
    }

    /** What rings now, or null. */
    static Ring current(Context context) {
        synchronized (LOCK) {
            List<Ring> rings = read(context);
            return rings.isEmpty() ? null : rings.get(0);
        }
    }

    /** Whether any ring of this timer is going on. */
    static boolean ringing(Context context, String timerId) {
        synchronized (LOCK) {
            for (Ring r : read(context)) {
                if (r.timerId.equals(timerId)) return true;
            }
            return false;
        }
    }

    static int count(Context context) {
        synchronized (LOCK) {
            return read(context).size();
        }
    }

    /**
     * Stop, Snooze or +1 min pressed on this phone: this ring ends here at once, and the
     * server is told (now, or when it can be reached) so it ends on every other device.
     */
    static void answer(Context context, String key, String action) {
        Ring ring = take(context, key);
        if (ring != null) {
            LocalTimerStore.ringAnswered(context, ring, action);
            LocalTimerAlarms.reschedule(context);
            PushPlugin.ringEnded(ring.timerId, ring.occurrence);
        }
        refresh(context);
    }

    /**
     * This ring was answered somewhere the server already knows about. Remembered even
     * when it does not ring here yet, so a late notice stays quiet. Without a moment (an
     * older notice) every ring of the timer ends.
     */
    static void endedElsewhere(Context context, String timerId, String occurrence) {
        if (timerId == null || timerId.isEmpty()) return;
        if (LocalTimerRules.dueMsFromIso(occurrence) <= 0) {
            timerGone(context, timerId);
            return;
        }
        String key = key(timerId, occurrence);
        boolean news;
        synchronized (LOCK) {
            news = remember(context, key);
        }
        news |= take(context, key) != null;
        // Only news goes to the page: the page reports its own Stop here, and must not hear it back.
        if (news) PushPlugin.ringEnded(timerId, occurrence);
        refresh(context);
    }

    /** The timer was deleted or paused on the server: none of its rings go on. */
    static void timerGone(Context context, String timerId) {
        List<String> keys = new ArrayList<>();
        synchronized (LOCK) {
            for (Ring r : read(context)) {
                if (r.key.startsWith(timerId + ":")) keys.add(r.key);
            }
        }
        for (String key : keys) take(context, key);
        if (!keys.isEmpty()) refresh(context);
    }

    /** Silence everything here without answering for anybody else (the app's own "stop all"). */
    static void silenceAll(Context context) {
        synchronized (LOCK) {
            for (Ring r : read(context)) remember(context, r.key);
            write(context, new ArrayList<>());
        }
        refresh(context);
    }

    /** Another account signs in: nothing of the last one rings or is remembered. */
    static void clear(Context context) {
        synchronized (LOCK) {
            prefs(context).edit().remove(KEY_RINGS).remove(KEY_ANSWERED).apply();
        }
        refresh(context);
    }

    /** Bring the sound, the notification and the lock-screen page in line with the list. */
    static void refresh(Context context) {
        Context app = context.getApplicationContext();
        Runnable work = () -> {
            LocalAlarmRingService.update(app);
            AlarmRingActivity.update();
        };
        if (Looper.myLooper() == Looper.getMainLooper()) {
            work.run();
        } else {
            new Handler(Looper.getMainLooper()).post(work);
        }
    }

    /** Take one ring off the list and remember it as answered; null when it was not ringing. */
    private static Ring take(Context context, String key) {
        synchronized (LOCK) {
            List<Ring> rings = read(context);
            for (int i = 0; i < rings.size(); i++) {
                if (!rings.get(i).key.equals(key)) continue;
                Ring ring = rings.remove(i);
                write(context, rings);
                remember(context, key);
                return ring;
            }
            return null;
        }
    }

    /** Whether this was not known yet. */
    private static boolean remember(Context context, String key) {
        List<String> keys = answered(context);
        if (keys.contains(key)) return false;
        keys.add(key);
        if (keys.size() > ANSWERED_KEPT) keys = keys.subList(keys.size() - ANSWERED_KEPT, keys.size());
        prefs(context).edit().putString(KEY_ANSWERED, new JSONArray(keys).toString()).apply();
        return true;
    }

    private static List<String> answered(Context context) {
        List<String> out = new ArrayList<>();
        try {
            JSONArray a = new JSONArray(prefs(context).getString(KEY_ANSWERED, "[]"));
            for (int i = 0; i < a.length(); i++) out.add(a.optString(i));
        } catch (Exception e) {
            Log.w(TAG, "answered rings unreadable: " + e.getMessage());
        }
        return out;
    }

    private static List<Ring> read(Context context) {
        List<Ring> out = new ArrayList<>();
        try {
            JSONArray a = new JSONArray(prefs(context).getString(KEY_RINGS, "[]"));
            for (int i = 0; i < a.length(); i++) out.add(new Ring(a.getJSONObject(i)));
        } catch (Exception e) {
            Log.w(TAG, "rings unreadable: " + e.getMessage());
        }
        return out;
    }

    private static void write(Context context, List<Ring> rings) {
        JSONArray a = new JSONArray();
        for (Ring r : rings) {
            try {
                a.put(r.json());
            } catch (Exception e) {
                Log.w(TAG, "could not save a ring: " + e.getMessage());
            }
        }
        prefs(context).edit().putString(KEY_RINGS, a.toString()).apply();
    }

    private static SharedPreferences prefs(Context context) {
        return context.getApplicationContext().getSharedPreferences(LocalTimerStore.PREFS, Context.MODE_PRIVATE);
    }
}
