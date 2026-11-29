package com.jarvisos.app;

import android.content.Context;
import android.content.SharedPreferences;

import org.json.JSONArray;
import org.json.JSONObject;

import java.time.Instant;
import java.util.Collection;
import java.util.HashSet;
import java.util.LinkedHashSet;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.atomic.AtomicBoolean;

/**
 * The lock history a child's phone reports to their parents: when it locked
 * and why, how it came back, and which apps were blocked while it was.
 *
 * Kept on the phone in a small SharedPreferences queue and sent in batches to
 * {@code /api/guard/events}; each event has its own id, so a batch the server
 * already stored is harmless when it is sent again. The queue survives the
 * process dying mid-lock: the open lock is kept separately and paired by its
 * id when the lock lifts.
 *
 * Everything here is deliberately separate from {@link GuardService}: the
 * service only calls {@link #lockChanged}, {@link #appBlocked},
 * {@link #appAllowed} and {@link #flush}, so guard work happening elsewhere
 * does not collide with this.
 */
final class GuardLockLog {
    private static final String PREFS = "jarvis_guard_lock_log";
    private static final String KEY_QUEUE = "queue";
    private static final String KEY_OPEN_LOCK = "open_lock";
    private static final String KEY_BLOCKED_APPS = "blocked_apps";
    private static final String KEY_PENDING_END = "pending_end";
    static final int QUEUE_MAX = 100;
    private static final Object LOCK = new Object();
    private static final AtomicBoolean FLUSHING = new AtomicBoolean(false);

    private GuardLockLog() {}

    private static SharedPreferences prefs(Context context) {
        return context.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
    }

    /** A lock started or ended; called once per guard tick with the transition. */
    static void lockChanged(Context context, boolean nowLocked, String reason) {
        long now = System.currentTimeMillis();
        String source = nowLocked ? lockSource(context, reason) : "";
        String how = nowLocked ? "" : lockEnding(context, reason);
        synchronized (LOCK) {
            SharedPreferences p = prefs(context);
            JSONObject open = object(p.getString(KEY_OPEN_LOCK, ""));
            // Tick after tick with nothing changing: do not rewrite the queue or
            // wake the network. A real transition is the only thing to report.
            boolean wasOpen = open != null && !open.optString("id", "").isEmpty();
            if (nowLocked == wasOpen) return;
            JSONObject change = lockChange(open, nowLocked, reason, source, how, now, UUID.randomUUID().toString());
            JSONArray events = change.optJSONArray("events");
            JSONObject state = change.optJSONObject("state");
            SharedPreferences.Editor edit = p.edit();
            if (state == null) edit.remove(KEY_OPEN_LOCK);
            else edit.putString(KEY_OPEN_LOCK, state.toString());
            if (!nowLocked) edit.remove(KEY_PENDING_END);
            edit.putString(KEY_QUEUE, enqueue(array(p.getString(KEY_QUEUE, "")), events, QUEUE_MAX).toString());
            // commit: the tick can be the last thing before the process stops.
            edit.commit();
        }
        // A start stays queued until the media stop has had its say, so the
        // lock_started event can name what the lock closed (tick flushes it).
        if (!nowLocked) flush(context);
    }

    /**
     * Add the packages the lock stopped or closed to the queued lock_started
     * event. Called from the main thread just after {@link #lockChanged};
     * leaves flushing to the tick, so the event carries the whole list.
     */
    static void noteMediaStopped(Context context, Collection<String> packages) {
        if (packages == null || packages.isEmpty()) return;
        synchronized (LOCK) {
            SharedPreferences p = prefs(context);
            JSONObject open = object(p.getString(KEY_OPEN_LOCK, ""));
            String lockId = open == null ? "" : open.optString("id", "");
            if (lockId.isEmpty()) return;
            try {
                JSONArray queue = withMediaStopped(array(p.getString(KEY_QUEUE, "")), lockId, packages);
                p.edit().putString(KEY_QUEUE, queue.toString()).commit();
            } catch (Exception ignored) {
                // The lock event stays as it was; history is not worth a crash.
            }
        }
    }

    /** Pure: merge the packages into the matching lock_started event. */
    static JSONArray withMediaStopped(JSONArray queue, String lockId, Collection<String> packages)
            throws Exception {
        JSONArray merged = new JSONArray();
        for (int i = 0; i < queue.length(); i++) {
            JSONObject event = queue.optJSONObject(i);
            if (event == null) continue;
            JSONObject extra = event.optJSONObject("extra");
            if ("lock_started".equals(event.optString("event")) && extra != null
                    && lockId.equals(extra.optString("lock_id", ""))) {
                JSONArray stopped = extra.optJSONArray("media_stopped");
                if (stopped == null) stopped = new JSONArray();
                LinkedHashSet<String> names = new LinkedHashSet<>();
                for (int j = 0; j < stopped.length(); j++) {
                    String name = stopped.optString(j, "");
                    if (!name.isEmpty()) names.add(name);
                }
                if (packages != null) names.addAll(packages);
                JSONArray value = new JSONArray();
                for (String name : names) value.put(name);
                try {
                    extra.put("media_stopped", value);
                } catch (Exception ignored) {
                    // keep the event as it was
                }
            }
            merged.put(event);
        }
        return merged;
    }

    /** An app was blocked (once per app per block, not once per accessibility event). */
    static void appBlocked(Context context, String mode, String pkg) {
        if (pkg == null || pkg.isEmpty() || mode == null || mode.isEmpty()) return;
        String why = appWhy(context, mode, pkg);
        if (why == null) return;
        long now = System.currentTimeMillis();
        synchronized (LOCK) {
            SharedPreferences p = prefs(context);
            JSONObject active = object(p.getString(KEY_BLOCKED_APPS, ""));
            if (active == null) active = new JSONObject();
            if (active.optJSONObject(pkg) != null) return;
            String id = UUID.randomUUID().toString();
            try {
                active.put(pkg, new JSONObject().put("id", id).put("why", why).put("at", iso(now)));
            } catch (Exception e) {
                return;
            }
            SharedPreferences.Editor edit = p.edit().putString(KEY_BLOCKED_APPS, active.toString());
            edit.putString(KEY_QUEUE, enqueue(array(p.getString(KEY_QUEUE, "")),
                    new JSONArray().put(appEvent(true, id, pkg, why, now)), QUEUE_MAX).toString());
            edit.commit();
        }
        flush(context);
    }

    /** The app in front is allowed again: pair the block if one is open. */
    static void appAllowed(Context context, String pkg) {
        if (pkg == null || pkg.isEmpty()) return;
        long now = System.currentTimeMillis();
        synchronized (LOCK) {
            SharedPreferences p = prefs(context);
            JSONObject active = object(p.getString(KEY_BLOCKED_APPS, ""));
            if (active == null) return;
            JSONObject blocked = active.optJSONObject(pkg);
            if (blocked == null) return;
            active.remove(pkg);
            SharedPreferences.Editor edit = p.edit().putString(KEY_BLOCKED_APPS, active.toString());
            edit.putString(KEY_QUEUE, enqueue(array(p.getString(KEY_QUEUE, "")),
                    new JSONArray().put(appEvent(false, blocked.optString("id", ""), pkg, "", now)), QUEUE_MAX).toString());
            edit.commit();
        }
        flush(context);
    }

    /** Note that the next lock ending was a parent's offline code. */
    static void noteOfflineUnlock(Context context) {
        prefs(context).edit().putString(KEY_PENDING_END, "offline_code").commit();
    }

    /** Send the queue; what the server took leaves it, what it did not stays for the next try. */
    static void flush(Context context) {
        if (!FLUSHING.compareAndSet(false, true)) return;
        try {
            JSONArray pending;
            synchronized (LOCK) {
                pending = array(prefs(context).getString(KEY_QUEUE, ""));
            }
            if (pending.length() == 0) return;
            String deviceKey = TokenBridgePlugin.prefs(context)
                    .getString(TokenBridgePlugin.KEY_DEVICE_KEY, "");
            if (deviceKey == null || deviceKey.isEmpty()) return;
            JSONObject body = new JSONObject();
            body.put("device_key", deviceKey);
            body.put("events", pending);
            GuardApi.HttpResult result = GuardApi.send(context, "POST", "/api/guard/events", body.toString());
            // 422: this server does not know the event (an older hub); dropping
            // it beats retrying forever. Any other failure keeps the queue.
            if (result == null || (result.status != 200 && result.status != 422)) return;
            Set<String> sent = new HashSet<>();
            for (int i = 0; i < pending.length(); i++) {
                JSONObject event = pending.optJSONObject(i);
                if (event != null) sent.add(event.optString("id", ""));
            }
            synchronized (LOCK) {
                JSONArray now = array(prefs(context).getString(KEY_QUEUE, ""));
                JSONArray left = new JSONArray();
                for (int i = 0; i < now.length(); i++) {
                    JSONObject event = now.optJSONObject(i);
                    if (event != null && !sent.contains(event.optString("id", ""))) left.put(event);
                }
                prefs(context).edit().putString(KEY_QUEUE, left.toString()).apply();
            }
        } catch (Exception ignored) {
            // Offline or a transient failure: kept for the next tick.
        } finally {
            FLUSHING.set(false);
        }
    }

    /**
     * Pair one transition into the open-lock state and the events to report.
     *
     * Pure (no Android calls), so the restart and duplicate cases are tested
     * on the JVM: a phone that starts again mid-lock keeps the same open lock
     * and reports one start, then one end with the full duration.
     */
    static JSONObject lockChange(JSONObject openLock, boolean nowLocked, String reason, String source,
                                 String how, long now, String lockId) {
        JSONArray events = new JSONArray();
        JSONObject result = new JSONObject();
        try {
            if (nowLocked) {
                if (openLock != null && !openLock.optString("id", "").isEmpty()) {
                    result.put("state", openLock);
                } else {
                    JSONObject state = new JSONObject()
                            .put("id", lockId)
                            .put("reason", reason == null ? "" : reason)
                            .put("source", source == null || source.isEmpty() ? "server" : source)
                            .put("started_at", iso(now));
                    events.put(lockEvent("lock_started", lockId, state.optString("reason"),
                            state.optString("source"), now));
                    result.put("state", state);
                }
            } else if (openLock == null || openLock.optString("id", "").isEmpty()) {
                result.put("state", JSONObject.NULL);
            } else {
                long started = parseIso(openLock.optString("started_at", ""));
                long duration = started > 0 ? Math.max(0, (now - started) / 1000L) : 0;
                String why = openLock.optString("reason", reason == null ? "" : reason);
                events.put(lockEndEvent(openLock.optString("id", lockId), why,
                        how == null || how.isEmpty() ? "unknown" : how, duration, now));
                result.put("state", JSONObject.NULL);
            }
            result.put("events", events);
        } catch (Exception e) {
            // A report we cannot build must not stop the guard: no events.
            result = new JSONObject();
            try {
                result.put("state", openLock == null ? JSONObject.NULL : openLock);
                result.put("events", events);
            } catch (Exception ignored) {
                // nothing more to do
            }
        }
        return result;
    }

    /** The event shape {@code /api/guard/events} takes. */
    static JSONObject lockEvent(String event, String lockId, String reason, String source, long now) throws Exception {
        JSONObject extra = new JSONObject().put("lock_id", lockId).put("reason", reason == null ? "" : reason);
        if ("lock_started".equals(event)) extra.put("source", source == null ? "server" : source);
        return new JSONObject().put("id", UUID.randomUUID().toString()).put("event", event)
                .put("at", iso(now)).put("extra", extra);
    }

    static JSONObject lockEndEvent(String lockId, String reason, String how, long durationS, long now) throws Exception {
        JSONObject extra = new JSONObject()
                .put("lock_id", lockId == null ? "" : lockId)
                .put("reason", reason == null ? "" : reason)
                .put("how", how == null ? "unknown" : how)
                .put("duration_s", Math.max(0, durationS));
        return new JSONObject().put("id", UUID.randomUUID().toString()).put("event", "lock_ended")
                .put("at", iso(now)).put("extra", extra);
    }

    static JSONObject appEvent(boolean blocked, String blockId, String pkg, String why, long now) {
        try {
            JSONObject extra = new JSONObject().put("block_id", blockId).put("package", pkg);
            if (blocked) extra.put("why", why == null ? "blocked" : why);
            return new JSONObject().put("id", UUID.randomUUID().toString())
                    .put("event", blocked ? "app_blocked" : "app_unblocked")
                    .put("at", iso(now)).put("extra", extra);
        } catch (Exception e) {
            return new JSONObject();
        }
    }

    /** Put events on the end of the queue, dropping the oldest when it is full. */
    static JSONArray enqueue(JSONArray queue, JSONArray events, int max) {
        // Collect only real events first: one without an id is not sent, so it
        // must neither take a slot nor push an older lock event out of the
        // queue. Then keep the newest `max`, oldest first.
        JSONArray all = new JSONArray();
        for (int i = 0; i < queue.length(); i++) {
            JSONObject event = queue.optJSONObject(i);
            if (event != null && !event.optString("id", "").isEmpty()) all.put(event);
        }
        for (int i = 0; i < events.length(); i++) {
            JSONObject event = events.optJSONObject(i);
            if (event != null && !event.optString("id", "").isEmpty()) all.put(event);
        }
        JSONArray out = new JSONArray();
        int first = Math.max(0, all.length() - Math.max(1, max));
        for (int i = first; i < all.length(); i++) {
            JSONObject event = all.optJSONObject(i);
            if (event != null) out.put(event);
        }
        return out;
    }

    private static String lockSource(Context context, String reason) {
        JSONObject status = GuardApi.lastStatus(context);
        if (status.optBoolean("locked", false)) return "server";
        Boolean offline = OfflineMode.overlayLock(context,
                GuardApi.prefs(context).getLong(GuardApi.KEY_STATUS_AT, 0L), reason);
        if (Boolean.TRUE.equals(offline)) return "offline";
        return "clock";
    }

    private static String lockEnding(Context context, String reason) {
        String pending = prefs(context).getString(KEY_PENDING_END, "");
        if (pending != null && !pending.isEmpty()) return pending;
        if (GuardApi.isUnlocked(context)) return "time_granted";
        String why = reason == null ? "" : reason;
        if ("paused".equals(why)) return "pause_lifted";
        if ("bedtime".equals(why) || "school".equals(why) || "limit".equals(why) || "chores".equals(why)) {
            return "expired";
        }
        return "unknown";
    }

    private static String appWhy(Context context, String mode, String pkg) {
        if (GuardScreenActivity.MODE_INSTALL.equals(mode)) return "install_wait";
        if (GuardScreenActivity.MODE_VIDEO_CALL.equals(mode)) return "video_calls";
        if (GuardScreenActivity.MODE_APP.equals(mode)) {
            Integer left = GuardApi.appMinutesLeft(context).get(pkg);
            if (left != null && left <= 0) return "limit";
            if (GuardApi.kioskMode(context) && !GuardApi.kioskApps(context).contains(pkg)) return "kiosk";
            return "blocked";
        }
        return null; // the full-screen lock, tamper and bypass covers are not app blocks
    }

    private static JSONObject object(String json) {
        if (json == null || json.isEmpty() || "null".equals(json)) return null;
        try {
            return new JSONObject(json);
        } catch (Exception e) {
            return null;
        }
    }

    private static JSONArray array(String json) {
        try {
            return new JSONArray(json == null ? "[]" : json);
        } catch (Exception e) {
            return new JSONArray();
        }
    }

    static String iso(long at) {
        return Instant.ofEpochMilli(at).toString();
    }

    private static long parseIso(String iso) {
        if (iso == null || iso.isEmpty()) return 0L;
        try {
            return Instant.parse(iso).toEpochMilli();
        } catch (Exception e) {
            return 0L;
        }
    }
}
