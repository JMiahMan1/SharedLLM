package com.jarvisos.app;

import android.content.Context;
import android.content.SharedPreferences;
import android.util.Log;
import java.util.ArrayList;
import java.util.List;
import org.json.JSONArray;
import org.json.JSONObject;

/**
 * The device's local timer schedule: the compact records the server signals
 * on every timer change ({@code timer_sync}, docs/PUSH.md), kept so a timer
 * or alarm still rings when the hub cannot announce it.
 *
 * <p>One JSON object maps timer id to the record JSON the server sent. A
 * record is applied only when its version is not older than the stored one
 * ({@link LocalTimerRules#accepts}), so a replayed signal after a reconnect
 * cannot resurrect a cancelled timer. Local decisions (stop, snooze, fired,
 * missed) rewrite the stored record's {@code status} or {@code expires_at}
 * and keep its version; the next server signal for that timer supersedes
 * them.
 *
 * <p>Stop, snooze and +1 minute made while ringing are also queued as push
 * callbacks ({@code timer_stop}, {@code timer_snooze}, {@code timer_add_minute}
 * - the same ones the firing notice's buttons press) and sent when the phone
 * can reach the server; a queued callback that cannot be sent stays queued
 * and is retried on the next reschedule.
 */
final class LocalTimerStore {
    private static final String TAG = "LocalTimerStore";

    private static final String PREFS = "local_timers";
    /** {timerId: record JSON}. */
    private static final String KEY_RECORDS = "timer_records";
    /** [{callback, params, queued_at}] callbacks waiting for a reachable server. */
    private static final String KEY_PENDING = "timer_pending_sync";
    /** The timer id {@link LocalAlarmRingService} is ringing, or "". */
    private static final String KEY_RINGING = "timer_ringing";
    /**
     * When the push stream last carried a message or a liveness
     * ({@link PushService}): fresh means the server can announce a firing, so
     * the device stays quiet and lets the server ring. Written by PushService,
     * read at fire time.
     */
    static final String KEY_STREAM_HEALTHY_AT = "push_stream_healthy_at";
    /** A stream signal older than this counts as offline. */
    static final long ONLINE_GRACE_MS = 5 * 60_000L;

    private LocalTimerStore() {}

    private static SharedPreferences prefs(Context context) {
        return context.getApplicationContext().getSharedPreferences(PREFS, Context.MODE_PRIVATE);
    }

    /**
     * Apply one sync record's JSON. Returns false when the record is
     * malformed or its version is older than the stored one (a replay).
     */
    static boolean apply(Context context, String recordJson) {
        LocalTimerRules.Record r = LocalTimerRules.parse(recordJson);
        if (r == null) {
            Log.w(TAG, "ignoring a malformed timer_sync record");
            return false;
        }
        SharedPreferences p = prefs(context);
        JSONObject all = records(p);
        String stored = all.optString(r.timerId);
        if (!stored.isEmpty()) {
            LocalTimerRules.Record old = LocalTimerRules.parse(stored);
            if (old != null && !LocalTimerRules.accepts(old.version, r.version)) {
                Log.i(TAG, "timer " + r.timerId + " v" + r.version + " is older than stored v"
                        + old.version + "; ignoring");
                return false;
            }
        }
        try {
            all.put(r.timerId, new JSONObject(recordJson));
            p.edit().putString(KEY_RECORDS, all.toString()).apply();
        } catch (Exception e) {
            Log.w(TAG, "could not store timer " + r.timerId + ": " + e.getMessage());
            return false;
        }
        return true;
    }

    /** The stored record JSON for one timer, or "" when unknown. */
    static String get(Context context, String timerId) {
        return records(prefs(context)).optString(timerId == null ? "" : timerId);
    }

    /** The whole store as the JSON object {@link LocalTimerRules#plan} reads. */
    static String recordsJson(Context context) {
        return prefs(context).getString(KEY_RECORDS, "{}");
    }

    /** Every stored record, parsed; malformed entries are skipped. */
    static List<LocalTimerRules.Record> all(Context context) {
        List<LocalTimerRules.Record> out = new ArrayList<>();
        JSONObject all = records(prefs(context));
        JSONArray names = all.names();
        if (names == null) return out;
        for (int i = 0; i < names.length(); i++) {
            LocalTimerRules.Record r = LocalTimerRules.parse(all.optString(names.optString(i)));
            if (r != null) out.add(r);
        }
        return out;
    }

    /** Whether the server has carried a push signal within the grace window. */
    static boolean serverReachable(Context context) {
        long at = TokenBridgePlugin.prefs(context).getLong(KEY_STREAM_HEALTHY_AT, 0);
        return at > 0 && System.currentTimeMillis() - at <= ONLINE_GRACE_MS;
    }

    /** Mark timers missed (their moment passed while the device could not ring). */
    static void markMissed(Context context, List<String> timerIds) {
        if (timerIds == null || timerIds.isEmpty()) return;
        SharedPreferences p = prefs(context);
        JSONObject all = records(p);
        for (String id : timerIds) {
            setStatus(all, id, LocalTimerRules.STATUS_MISSED);
        }
        p.edit().putString(KEY_RECORDS, all.toString()).apply();
    }

    /** Mark one timer done: it rang (or the server announced it) and is over. */
    static void markFired(Context context, String timerId) {
        setStatusOnly(context, timerId, LocalTimerRules.STATUS_FIRED);
    }

    /**
     * Stop ringing for good: the record is cancelled locally and a
     * {@code timer_stop} callback is queued for the server. A recurring
     * alarm's server-side schedule is untouched: the server's own Stop for a
     * recurring alarm clears only this ring, and recurrence stays the
     * server's to own.
     */
    static void localStop(Context context, String timerId) {
        LocalTimerRules.Record r = parse(get(context, timerId));
        // Unknown, or already cancelled (another device stopped it): nothing
        // to do and no second callback to queue.
        if (r == null || LocalTimerRules.STATUS_CANCELLED.equals(r.status)) return;
        setStatusOnly(context, timerId, LocalTimerRules.STATUS_CANCELLED);
        JSONObject params = new JSONObject();
        try {
            params.put("id", timerId);
        } catch (Exception ignored) {
        }
        queueSync(context, "timer_stop", params);
    }

    /**
     * Snooze (or add minutes) locally: the record rings again at
     * {@code now + minutes} and a {@code timer_snooze} /
     * {@code timer_add_minute} callback is queued carrying the same fields
     * the firing notice's snooze buttons send, so the server rebuilds the
     * timer the same way when it can reach it.
     */
    static void snooze(Context context, String timerId, long minutes, String callback) {
        LocalTimerRules.Record r = parse(get(context, timerId));
        // Only an active record snoozes: a cancelled one (stopped on another
        // device, or by the server while this ring was sounding) stays down
        // instead of being resurrected by a stale snooze press.
        if (r == null || !LocalTimerRules.STATUS_ACTIVE.equals(r.status)) return;
        SharedPreferences p = prefs(context);
        JSONObject all = records(p);
        try {
            JSONObject rec = new JSONObject(all.optString(timerId));
            rec.put("expires_at", LocalTimerRules.snoozedIso(System.currentTimeMillis(), minutes));
            rec.put("status", LocalTimerRules.STATUS_ACTIVE);
            all.put(timerId, rec);
            p.edit().putString(KEY_RECORDS, all.toString()).apply();
        } catch (Exception e) {
            Log.w(TAG, "could not snooze timer " + timerId + ": " + e.getMessage());
            return;
        }
        JSONObject params = new JSONObject();
        try {
            // The server's _again(): a new timer with the same name, speakers,
            // sound, emoji and scope; again_of lets a satellite stop its ring.
            params.put("type", r.type);
            params.put("title", r.title);
            if (r.targetDevice != null) params.put("target_device", r.targetDevice);
            if (!r.targetDevices.isEmpty()) params.put("target_devices", new JSONArray(r.targetDevices));
            if (r.emoji != null) params.put("emoji", r.emoji);
            if (r.sound != null) params.put("sound", r.sound);
            if ("household".equals(r.scope)) params.put("scope", "household");
            if (r.satellite != null) params.put("again_of", timerId);
        } catch (Exception ignored) {
        }
        queueSync(context, callback, params);
    }

    /** The timer id being rung right now, or "". */
    static String ringing(Context context) {
        return prefs(context).getString(KEY_RINGING, "");
    }

    static void setRinging(Context context, String timerId) {
        prefs(context).edit().putString(KEY_RINGING, timerId == null ? "" : timerId).apply();
    }

    /** Queue a push callback for the next time the server is reachable. */
    static void queueSync(Context context, String callback, JSONObject params) {
        SharedPreferences p = prefs(context);
        JSONArray pending = pending(p);
        JSONObject item = new JSONObject();
        try {
            item.put("callback", callback);
            item.put("params", params);
            item.put("queued_at", System.currentTimeMillis());
            pending.put(item);
            p.edit().putString(KEY_PENDING, pending.toString()).apply();
        } catch (Exception e) {
            Log.w(TAG, "could not queue " + callback + ": " + e.getMessage());
        }
    }

    /**
     * Try every queued callback against {@code POST /api/push/action}; sent
     * ones leave the queue, unreachable ones stay for the next try. Runs off
     * the main thread (the callers all do).
     */
    static void retryPendingSync(Context context) {
        SharedPreferences p = prefs(context);
        JSONArray pending = pending(p);
        if (pending.length() == 0) return;
        JSONArray remaining = new JSONArray();
        for (int i = 0; i < pending.length(); i++) {
            JSONObject item = pending.optJSONObject(i);
            if (item == null) continue;
            String callback = item.optString("callback");
            JSONObject params = item.optJSONObject("params");
            boolean sent = false;
            try {
                JSONObject body = new JSONObject();
                body.put("callback", callback);
                body.put("params", params == null ? new JSONObject() : params);
                GuardApi.HttpResult result = GuardApi.send(context, "POST", "/api/push/action", body.toString());
                // No credentials yet (null) keeps it queued; a refusal was
                // already handled by GuardApi.send's sign-in reset check.
                sent = result != null && result.status >= 200 && result.status < 300;
            } catch (Exception e) {
                Log.i(TAG, "timer callback " + callback + " not sent yet: " + e.getMessage());
            }
            if (!sent) remaining.put(item);
        }
        p.edit().putString(KEY_PENDING, remaining.toString()).apply();
    }

    /** Queued callbacks not yet sent (for tests and diagnostics). */
    static int pendingCount(Context context) {
        return pending(prefs(context)).length();
    }

    private static void setStatusOnly(Context context, String timerId, String status) {
        SharedPreferences p = prefs(context);
        JSONObject all = records(p);
        setStatus(all, timerId, status);
        p.edit().putString(KEY_RECORDS, all.toString()).apply();
    }

    private static void setStatus(JSONObject all, String timerId, String status) {
        try {
            JSONObject rec = all.optJSONObject(timerId);
            if (rec == null) return;
            rec.put("status", status);
            all.put(timerId, rec);
        } catch (Exception ignored) {
        }
    }

    private static LocalTimerRules.Record parse(String json) {
        return json == null || json.isEmpty() ? null : LocalTimerRules.parse(json);
    }

    private static JSONObject records(SharedPreferences p) {
        try {
            return new JSONObject(p.getString(KEY_RECORDS, "{}"));
        } catch (Exception e) {
            return new JSONObject();
        }
    }

    private static JSONArray pending(SharedPreferences p) {
        try {
            return new JSONArray(p.getString(KEY_PENDING, "[]"));
        } catch (Exception e) {
            return new JSONArray();
        }
    }
}