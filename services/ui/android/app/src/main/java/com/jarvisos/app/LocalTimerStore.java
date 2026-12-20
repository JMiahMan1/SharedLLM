package com.jarvisos.app;

import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.util.Log;
import java.util.ArrayList;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.atomic.AtomicBoolean;
import org.json.JSONArray;
import org.json.JSONObject;

/**
 * The device's local timer schedule: the compact records the server signals
 * on every timer change ({@code timer_sync}, docs/PUSH.md), kept so a timer
 * or alarm still rings when the hub cannot announce it.
 *
 * <p>One JSON object maps timer id to the record JSON the server sent. A
 * record is applied only when its version is strictly newer than the stored
 * one ({@link LocalTimerRules#accepts}), so a replayed signal after a
 * reconnect cannot resurrect a cancelled timer or undo a local stop, snooze,
 * fired or missed decision. Local decisions rewrite the stored record's
 * {@code status} or {@code expires_at} and keep its server version; the next
 * strictly newer server signal for that timer supersedes them.
 *
 * <p>Stop, snooze and +1 minute made while ringing are also queued as push
 * callbacks ({@code timer_stop}, {@code timer_snooze}, {@code timer_add_minute}
 * - the same ones the firing notice's buttons press) and sent when the phone
 * can reach the server; a queued callback that cannot be sent stays queued
 * and is retried when the stream opens, the network returns, the app starts
 * or a reschedule runs.
 *
 * <p>All read-modify-write work on the prefs (records, pending queue, ringing
 * state, retry reconciliation) is done under one in-process lock so concurrent
 * timer signals and ringing answers cannot lose a queued callback.
 */
final class LocalTimerStore {
    private static final String TAG = "LocalTimerStore";

    private static final String PREFS = "local_timers";
    /** {timerId: record JSON}. */
    private static final String KEY_RECORDS = "timer_records";
    /** [{callback, params, queued_at, qid, source_timer_id?, source_version?}] callbacks waiting for a reachable server. */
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
    /**
     * The process that wrote {@link #KEY_STREAM_HEALTHY_AT}. A stamp left by a
     * killed PushService process does not count in the next process.
     */
    private static final String KEY_STREAM_HEALTHY_TOKEN = "push_stream_healthy_token";
    /** A stream signal older than this counts as offline. */
    static final long ONLINE_GRACE_MS = 5 * 60_000L;

    private static final Object LOCK = new Object();
    private static final AtomicBoolean SYNCING = new AtomicBoolean(false);
    private static final String PROCESS_TOKEN = UUID.randomUUID().toString();

    private LocalTimerStore() {}

    private static SharedPreferences prefs(Context context) {
        return context.getApplicationContext().getSharedPreferences(PREFS, Context.MODE_PRIVATE);
    }

    /** How a queued callback is posted; the default talks to the server, tests can substitute one. */
    interface CallbackSender {
        boolean send(Context context, String callback, JSONObject params) throws Exception;
    }

    /**
     * Apply one sync record's JSON. Returns false when the record is
     * malformed or its version is not newer than the stored one (a replay).
     */
    static boolean apply(Context context, String recordJson) {
        LocalTimerRules.Record r = LocalTimerRules.parse(recordJson);
        if (r == null) {
            Log.w(TAG, "ignoring a malformed timer_sync record");
            return false;
        }
        boolean stopRinging = false;
        synchronized (LOCK) {
            SharedPreferences p = prefs(context);
            JSONObject all = records(p);
            String stored = all.optString(r.timerId);
            if (!stored.isEmpty()) {
                LocalTimerRules.Record old = LocalTimerRules.parseStored(stored);
                if (old != null && !LocalTimerRules.accepts(old.version, r.version)) {
                    Log.i(TAG, "timer " + r.timerId + " v" + r.version + " is not newer than stored v"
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
            String ringingId = p.getString(KEY_RINGING, "");
            stopRinging = r.timerId != null && r.timerId.equals(ringingId)
                    && !LocalTimerRules.STATUS_ACTIVE.equals(r.status);
            if (stopRinging) {
                // Clear ringing marker now (inside lock) so no stale re-ring.
                p.edit().putString(KEY_RINGING, "").apply();
            }
        }
        if (stopRinging) {
            try {
                LocalAlarmRingService.silenceForServerUpdate(context.getApplicationContext(), r.timerId);
            } catch (Exception e) {
                Log.w(TAG, "could not silence ringing timer " + r.timerId + ": " + e.getMessage());
            }
        }
        return true;
    }

    /** The stored record JSON for one timer, or "" when unknown. */
    static String get(Context context, String timerId) {
        synchronized (LOCK) {
            return records(prefs(context)).optString(timerId == null ? "" : timerId);
        }
    }

    /** The whole store as the JSON object {@link LocalTimerRules#plan} reads. */
    static String recordsJson(Context context) {
        synchronized (LOCK) {
            return prefs(context).getString(KEY_RECORDS, "{}");
        }
    }

    /** Every stored record, parsed; malformed entries are skipped. */
    static List<LocalTimerRules.Record> all(Context context) {
        List<LocalTimerRules.Record> out = new ArrayList<>();
        synchronized (LOCK) {
            JSONObject all = records(prefs(context));
            JSONArray names = all.names();
            if (names == null) return out;
            for (int i = 0; i < names.length(); i++) {
                LocalTimerRules.Record r = LocalTimerRules.parseStored(all.optString(names.optString(i)));
                if (r != null) out.add(r);
            }
        }
        return out;
    }

    /** Note that the push service in this process just heard from the server. */
    static void markServerReachable(Context context) {
        TokenBridgePlugin.prefs(context).edit()
                .putLong(KEY_STREAM_HEALTHY_AT, System.currentTimeMillis())
                .putString(KEY_STREAM_HEALTHY_TOKEN, PROCESS_TOKEN)
                .apply();
    }

    /** The stream stopped, the network went away or the account signed out: do not suppress local rings. */
    static void clearServerReachable(Context context) {
        TokenBridgePlugin.prefs(context).edit()
                .remove(KEY_STREAM_HEALTHY_AT)
                .remove(KEY_STREAM_HEALTHY_TOKEN)
                .apply();
    }

    /** Whether the server has carried a push signal within the grace window. */
    static boolean serverReachable(Context context) {
        SharedPreferences p = TokenBridgePlugin.prefs(context);
        long at = p.getLong(KEY_STREAM_HEALTHY_AT, 0);
        if (at <= 0 || System.currentTimeMillis() - at > ONLINE_GRACE_MS) return false;
        String token = p.getString(KEY_STREAM_HEALTHY_TOKEN, null);
        return token == null || PROCESS_TOKEN.equals(token);
    }

    /** Mark timers missed (their moment passed while the device could not ring). */
    static void markMissed(Context context, List<String> timerIds) {
        if (timerIds == null || timerIds.isEmpty()) return;
        synchronized (LOCK) {
            SharedPreferences p = prefs(context);
            JSONObject all = records(p);
            for (String id : timerIds) {
                setStatus(all, id, LocalTimerRules.STATUS_MISSED);
            }
            p.edit().putString(KEY_RECORDS, all.toString()).apply();
        }
    }

    /** Mark one timer done: it rang (or the server announced it) and is over. */
    static void markFired(Context context, String timerId) {
        setStatusOnly(context, timerId, LocalTimerRules.STATUS_FIRED);
    }

    /**
     * Stop ringing for good: the record is cancelled locally and a
     * {@code timer_stop} callback is queued for the server. A recurring
     * alarm's server-side schedule is untouched: the server's own Stop for a
     * recurring alarm sends {@code timer_stop} with empty params and clears
     * only this ring, so locally only this occurrence is marked fired and the
     * next occurrence can still arrive and ring.
     */
    static void localStop(Context context, String timerId) {
        if (timerId == null || timerId.isEmpty()) return;
        synchronized (LOCK) {
            LocalTimerRules.Record r = parseStored(get(context, timerId));
            // Unknown, or already cancelled (another device stopped it): nothing
            // to do and no second callback to queue.
            if (r == null) return;
            if (r.recurrence != null) {
                if (!LocalTimerRules.STATUS_ACTIVE.equals(r.status)) return;
                setStatusOnly(context, timerId, LocalTimerRules.STATUS_FIRED);
                queueSyncLocked(context, "timer_stop", new JSONObject(), null, 0L);
                return;
            }
            if (LocalTimerRules.STATUS_CANCELLED.equals(r.status)) return;
            setStatusOnly(context, timerId, LocalTimerRules.STATUS_CANCELLED);
            JSONObject params = new JSONObject();
            try {
                params.put("id", timerId);
            } catch (Exception ignored) {
            }
            queueSyncLocked(context, "timer_stop", params, null, 0L);
        }
    }

    /**
     * Snooze (or add minutes) locally: the record rings again at
     * {@code now + minutes} and a {@code timer_snooze} /
     * {@code timer_add_minute} callback is queued carrying the same fields
     * the firing notice's snooze buttons send, so the server rebuilds the
     * timer the same way when it can reach it. The callback also remembers
     * the source timer id/version (outside the server params): the server
     * creates a new timer id, and once the callback is delivered the old
     * local record is retired so the two do not both ring.
     */
    static void snooze(Context context, String timerId, long minutes, String callback) {
        if (timerId == null || timerId.isEmpty()) return;
        synchronized (LOCK) {
            LocalTimerRules.Record r = parseStored(get(context, timerId));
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
            queueSyncLocked(context, callback, params, timerId, r.version);
        }
    }

    /** The timer id being rung right now, or "". */
    static String ringing(Context context) {
        synchronized (LOCK) {
            return prefs(context).getString(KEY_RINGING, "");
        }
    }

    static void setRinging(Context context, String timerId) {
        synchronized (LOCK) {
            prefs(context).edit().putString(KEY_RINGING, timerId == null ? "" : timerId).apply();
        }
    }

    /** Queue a push callback for the next time the server is reachable. */
    static void queueSync(Context context, String callback, JSONObject params) {
        queueSync(context, callback, params, null, 0L);
    }

    static void queueSync(Context context, String callback, JSONObject params,
                          String sourceTimerId, long sourceVersion) {
        synchronized (LOCK) {
            queueSyncLocked(context, callback, params, sourceTimerId, sourceVersion);
        }
    }

    private static void queueSyncLocked(Context context, String callback, JSONObject params,
                                        String sourceTimerId, long sourceVersion) {
        SharedPreferences p = prefs(context);
        JSONArray pending = pending(p);
        JSONObject item = new JSONObject();
        try {
            item.put("callback", callback);
            item.put("params", params == null ? new JSONObject() : params);
            item.put("queued_at", System.currentTimeMillis());
            item.put("qid", UUID.randomUUID().toString());
            if (sourceTimerId != null && !sourceTimerId.isEmpty()) {
                item.put("source_timer_id", sourceTimerId);
                item.put("source_version", sourceVersion);
            }
            pending.put(item);
            p.edit().putString(KEY_PENDING, pending.toString()).apply();
        } catch (Exception e) {
            Log.w(TAG, "could not queue " + callback + ": " + e.getMessage());
        }
    }

    /**
     * Try every queued callback against {@code POST /api/push/action}; sent
     * ones leave the queue, unreachable ones stay for the next try. Runs off
     * the main thread (the callers all do). The network call happens outside
     * the lock; the final reconcile re-reads the queue so a callback queued
     * while the request was in flight is never dropped.
     */
    static void retryPendingSync(Context context) {
        retryPendingSync(context, LocalTimerStore::postCallback);
    }

    static void retryPendingSync(Context context, CallbackSender sender) {
        Context app = context.getApplicationContext();
        if (!SYNCING.compareAndSet(false, true)) return;
        boolean retired = false;
        try {
            JSONArray snapshot;
            synchronized (LOCK) {
                snapshot = pending(prefs(app));
            }
            if (snapshot.length() == 0) return;
            JSONArray sent = new JSONArray();
            for (int i = 0; i < snapshot.length(); i++) {
                JSONObject item = snapshot.optJSONObject(i);
                if (item == null) continue;
                String callback = item.optString("callback");
                JSONObject params = item.optJSONObject("params");
                boolean ok = false;
                try {
                    ok = sender.send(app, callback, params == null ? new JSONObject() : params);
                } catch (Exception e) {
                    Log.i(TAG, "timer callback " + callback + " not sent yet: " + e.getMessage());
                }
                if (ok) sent.put(item);
            }
            if (sent.length() == 0) return;
            synchronized (LOCK) {
                JSONArray current = pending(prefs(app));
                JSONArray remaining = new JSONArray();
                for (int i = 0; i < current.length(); i++) {
                    JSONObject item = current.optJSONObject(i);
                    if (item == null) continue;
                    if (!wasSent(item, sent)) remaining.put(item);
                }
                prefs(app).edit().putString(KEY_PENDING, remaining.toString()).apply();
                for (int i = 0; i < sent.length(); i++) {
                    JSONObject item = sent.optJSONObject(i);
                    if (item == null) continue;
                    String sourceId = item.optString("source_timer_id", "");
                    if (sourceId.isEmpty()) continue;
                    if (retireSourceLocked(app, sourceId, item.optLong("source_version", 0L))) {
                        retired = true;
                    }
                }
            }
        } finally {
            SYNCING.set(false);
        }
        if (retired) {
            try {
                LocalTimerAlarms.rearm(app);
            } catch (Exception e) {
                Log.w(TAG, "could not re-arm timers after snooze sync: " + e.getMessage());
            }
        }
    }

    /**
     * The server's snooze/add-minute makes a NEW timer id. Once the callback
     * is delivered, the old local record is marked fired (superseded) if no
     * newer server sync has changed it, so the old id and the new one do not
     * both ring.
     */
    private static boolean retireSourceLocked(Context app, String sourceId, long sourceVersion) {
        SharedPreferences p = prefs(app);
        JSONObject all = records(p);
        LocalTimerRules.Record cur = parseStored(all.optString(sourceId));
        if (cur == null || !LocalTimerRules.STATUS_ACTIVE.equals(cur.status)) return false;
        if (sourceVersion > 0L && cur.version > sourceVersion) return false;
        setStatus(all, sourceId, LocalTimerRules.STATUS_FIRED);
        p.edit().putString(KEY_RECORDS, all.toString()).apply();
        return true;
    }

    private static boolean wasSent(JSONObject item, JSONArray sent) {
        String qid = item.optString("qid", "");
        for (int i = 0; i < sent.length(); i++) {
            JSONObject s = sent.optJSONObject(i);
            if (s == null) continue;
            String sqid = s.optString("qid", "");
            if (!qid.isEmpty() && qid.equals(sqid)) return true;
            if (qid.isEmpty() && sqid.isEmpty()
                    && item.optString("queued_at").equals(s.optString("queued_at"))
                    && item.optString("callback").equals(s.optString("callback"))
                    && String.valueOf(item.opt("params")).equals(String.valueOf(s.opt("params")))) {
                return true;
            }
        }
        return false;
    }

    private static boolean postCallback(Context context, String callback, JSONObject params) throws Exception {
        JSONObject body = new JSONObject();
        body.put("callback", callback);
        body.put("params", params == null ? new JSONObject() : params);
        GuardApi.HttpResult result = GuardApi.send(context, "POST", "/api/push/action", body.toString());
        // No credentials yet (null) keeps it queued; a refusal was
        // already handled by GuardApi.send's sign-in reset check.
        return result != null && result.status >= 200 && result.status < 300;
    }

    /** Queued callbacks not yet sent (for tests and diagnostics). */
    static int pendingCount(Context context) {
        synchronized (LOCK) {
            return pending(prefs(context)).length();
        }
    }

    /**
     * Forget everything for the previous account: records, queued callbacks,
     * ringing state, the healthy stamp and every armed alarm. Called on
     * sign-out and account switch.
     */
    static void clear(Context context) {
        Context app = context.getApplicationContext();
        synchronized (LOCK) {
            prefs(app).edit()
                    .remove(KEY_RECORDS)
                    .remove(KEY_PENDING)
                    .remove(KEY_RINGING)
                    .apply();
            TokenBridgePlugin.prefs(app).edit()
                    .remove(KEY_STREAM_HEALTHY_AT)
                    .remove(KEY_STREAM_HEALTHY_TOKEN)
                    .apply();
        }
        try {
            LocalTimerAlarms.cancelAll(app);
        } catch (Exception e) {
            Log.w(TAG, "could not cancel local timer alarms: " + e.getMessage());
        }
        try {
            app.stopService(new Intent(app, LocalAlarmRingService.class));
        } catch (Exception ignored) {
            // Not running, or stopping is refused; records are already gone.
        }
    }

    private static void setStatusOnly(Context context, String timerId, String status) {
        if (timerId == null || timerId.isEmpty()) return;
        synchronized (LOCK) {
            SharedPreferences p = prefs(context);
            JSONObject all = records(p);
            setStatus(all, timerId, status);
            p.edit().putString(KEY_RECORDS, all.toString()).apply();
        }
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

    private static LocalTimerRules.Record parseStored(String json) {
        return json == null || json.isEmpty() ? null : LocalTimerRules.parseStored(json);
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
