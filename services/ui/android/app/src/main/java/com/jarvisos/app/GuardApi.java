package com.jarvisos.app;

import android.content.Context;
import android.content.SharedPreferences;
import android.util.Log;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.util.HashMap;
import java.util.HashSet;
import java.util.Iterator;
import java.util.Map;
import java.util.Set;

/**
 * The screen guard's calls to the Jarvis server, made as the phone's signed-in
 * member (the token TokenBridge mirrors from the web app), and the last answer
 * kept so the guard still knows the rules when the phone is offline.
 */
final class GuardApi {

    static final String KEY_STATUS = "guard_status";
    static final String KEY_UNLOCKED_UNTIL = "guard_unlocked_until";
    /** The server's {@code granted_until} (epoch ms): a parent-given time that lifts bedtime/school/chores. */
    static final String KEY_GRANTED_UNTIL = "guard_granted_until";
    /** When the server's status was last read: a parent's offline command newer than it wins (OfflineMode). */
    static final String KEY_STATUS_AT = "guard_status_at";
    static final String KEY_LAST_PAUSED_AT = "guard_last_paused_at";
    static final String KEY_SERVER_THEME_ID = "guard_server_theme_id";
    /** The parents' offline-code verifiers, from the last status refresh (or approval) that carried them. */
    static final String KEY_OFFLINE_CODES = "guard_offline_codes";
    /**
     * The member's offline schedule snapshot, the gateway's
     * {@code offline_schedule} field: bedtime/school windows and limits in
     * the household zone, from the last
     * status refresh that carried one. With no server, {@link GuardSchedule}
     * evaluates it against the device's clock so bedtime and school hours still
     * lock (docs/MDM.md). Like the offline codes, an answer without the field
     * never wipes the last good set.
     */
    static final String KEY_SCHEDULE = "guard_schedule_snapshot";
    /** When that snapshot was stored (epoch ms), for the UI and for ordering. */
    static final String KEY_SCHEDULE_AT = "guard_schedule_at";
    /**
     * The clock correction the last snapshot's server time gave (epoch ms to add
     * to the device clock), for a phone whose own clock is skewed. Bounded to a
     * day (OfflineRules.MAX_CLOCK_OFFSET_MS), persisted, and used only when the
     * schedule is evaluated offline: no Bluetooth peer or schedule ever sets the
     * clock itself (docs/FAMILY_HUB.md).
     */
    static final String KEY_CLOCK_OFFSET_MS = "guard_clock_offset_ms";
    /** When that correction was last set (epoch ms). */
    static final String KEY_CLOCK_OFFSET_AT = "guard_clock_offset_at";
    /**
     * How recent the server's status must be for it to stay the authority on
     * "locked now". The guard refreshes every minute; five minutes of failed
     * refreshes means the phone is offline and its cached schedule decides
     * (windows only - usage limits still need the server).
     */
    static final long STATUS_FRESH_MS = 5 * 60_000L;
    /** This phone's unlock request still waiting for a parent (0: none). */
    static final String KEY_UNLOCK_REQUEST_ID = "guard_unlock_request_id";
    static final String KEY_OFFLINE_FAILS = "guard_offline_fails";
    static final String KEY_OFFLINE_REPORT_DUE = "guard_offline_report_due";
    /** Which parent's offline code unlocked the phone last (for the report). */
    static final String KEY_OFFLINE_PARENT = "guard_offline_parent";
    /** The user apps on the phone when the guard first ran: never held for approval. */
    static final String KEY_INSTALL_BASELINE = "guard_install_baseline";
    /** Tamper reports not yet taken by the server (JSON list of {event, detail}). */
    static final String KEY_TAMPER_PENDING = "guard_tamper_pending";
    private static final String KEY_ATTEMPT_REPORTED_PREFIX = "attempt_reported_";
    static final long ATTEMPT_REPORT_GAP_MS = 10L * 60 * 1000;
    static final String KEY_BYPASS_REPORTED = "guard_bypass_reported";
    static final String KEY_FILTER_PROMPT_AT = "guard_filter_prompt_at";
    static final String KEY_GUARD_BOOT = "guard_boot_count";
    static final String KEY_SUSPENDED_PACKAGES = "guard_suspended_packages";
    /** Packages suspended only because the screen-time lock stopped their media. */
    static final String KEY_LOCK_MEDIA_SUSPENDED = "guard_lock_media_suspended";
    /** Whether Jarvis set DISALLOW_OUTGOING_CALLS for a lock (so only Jarvis's own is ever lifted). */
    static final String KEY_OUTGOING_CALLS_BLOCKED = "guard_outgoing_calls_blocked";
    static final int TAMPER_QUEUE_MAX = 30;
    private static final Object TAMPER_LOCK = new Object();
    private static final java.util.concurrent.atomic.AtomicBoolean FLUSHING = new java.util.concurrent.atomic.AtomicBoolean(false);
    static final int OFFLINE_MAX_FAILS = 5;
    static final long OFFLINE_WAIT_MS = 10 * 60_000L;

    private GuardApi() {}

    static SharedPreferences prefs(Context context) {
        return TokenBridgePlugin.prefs(context);
    }

    /** Fetch the live screen-time status and remember it; false when it could not. */
    static boolean refreshStatus(Context context) {
        SharedPreferences p = prefs(context);
        String user = p.getString(TokenBridgePlugin.KEY_USERNAME, null);
        if (user == null || user.isEmpty()) return false;
        try {
            String body = request(context, "GET", statusPath(p, user), null);
            if (body == null) return false;
            JSONObject prev = lastStatus(context);
            JSONObject next = new JSONObject(body); // only remember an answer that parses
            boolean wasPaused = prev.optBoolean("locked", false) && "paused".equals(prev.optString("reason", ""));
            boolean nowPaused = next.optBoolean("locked", false) && "paused".equals(next.optString("reason", ""));
            JSONObject rules = next.optJSONObject("rules");
            String pausedAt = rules != null ? rules.optString("paused_at", "") : "";
            String lastPausedAt = p.getString(KEY_LAST_PAUSED_AT, "");
            boolean freshPause = nowPaused && (!wasPaused || (!pausedAt.isEmpty() && !pausedAt.equals(lastPausedAt)));
            long rawNow = System.currentTimeMillis();
            SharedPreferences.Editor ed = p.edit().putString(KEY_STATUS, body)
                    .putLong(KEY_STATUS_AT, rawNow);
            if (next.has("granted_until")) {
                long grantedMs = epochMs(next.optString("granted_until", ""));
                if (grantedMs > 0L) ed.putLong(KEY_GRANTED_UNTIL, grantedMs);
                else ed.remove(KEY_GRANTED_UNTIL);
            }
            String codes = offlineCodesToKeep(next);
            if (codes != null) ed.putString(KEY_OFFLINE_CODES, codes);
            // The member's own schedule windows, so the phone can lock at
            // bedtime/school hours with no server (GuardSchedule). Only stored
            // when the answer carries one; an older hub never wipes the set.
            JSONObject schedule = next.optJSONObject("offline_schedule");
            if (schedule != null) {
                ed.putString(KEY_SCHEDULE, schedule.toString());
                ed.putLong(KEY_SCHEDULE_AT, rawNow);
                // The server's UTC time in the snapshot is the trusted clock
                // reference over the network too: the correction refreshes and
                // replaces whatever a Bluetooth snapshot last gave.
                long serverMs = OfflineRules.serverTimeMs(schedule.optString("server_time", ""));
                if (serverMs > 0) {
                    ed.putLong(KEY_CLOCK_OFFSET_MS, OfflineRules.boundedOffsetMs(serverMs, rawNow));
                    ed.putLong(KEY_CLOCK_OFFSET_AT, rawNow);
                }
            }
            if (!pausedAt.isEmpty()) {
                ed.putString(KEY_LAST_PAUSED_AT, pausedAt);
            }
            String serverTheme = next.optString("theme_id", "");
            if (!serverTheme.isEmpty() && !"null".equals(serverTheme)) {
                ed.putString(KEY_SERVER_THEME_ID, serverTheme);
            }
            if (freshPause) {
                // A parent's explicit pause/lock overrides any remaining 10-minute unlock window
                ed.remove(KEY_UNLOCKED_UNTIL);
                GuardService.onFreshLock(context);
            }
            ed.apply();
            // The snapshot or clock correction may have changed the next
            // window boundary: re-arm it now (no status refresh recursion).
            GuardScheduleAlarms.reschedule(context);
            showQueuedNotices(context);
            // A child's Nearby & offline parts, as their parents set them (and the
            // parent link, always on now that the phone knows it is protected).
            try {
                if (next.optBoolean("protected", false)) {
                    JSONObject nearby = next.optJSONObject("nearby");
                    if (nearby != null) NearbyParts.applyFromServer(context, nearby);
                    if (!prev.optBoolean("protected", false)) NearbyParts.ensure(context);
                }
            } catch (RuntimeException e) {
                Log.w("JarvisGuard", "nearby parts not applied: " + e.getMessage());
            }
            return true;
        } catch (Exception e) {
            return false;
        }
    }

    /**
     * The parents' offline-code verifiers a status answer carries, to store in
     * place of the ones kept, or null to keep what this device has. The hub
     * sends them on every refresh to the device's own owner (identity's
     * rules read), so a code a parent sets, changes or deletes reaches the
     * device the next time it is online. An answer without the field (an
     * older hub, or one that could not tell this device is the owner's) never
     * wipes the last good set; an empty list does, since no parent has a code.
     */
    static String offlineCodesToKeep(JSONObject status) {
        if (status == null) return null;
        JSONArray codes = status.optJSONArray("offline_codes");
        return codes == null ? null : codes.toString();
    }

    /** Clear any active unlock window a parent gave, so a new lock takes effect immediately. */
    static void clearUnlock(Context context) {
        prefs(context).edit().remove(KEY_UNLOCKED_UNTIL).apply();
        GuardService.onFreshLock(context);
    }

    /** The user's selected Jarvis theme id from TokenBridge or the server's status. */
    static String themeId(Context context) {
        SharedPreferences p = prefs(context);
        String mirrored = p.getString(TokenBridgePlugin.KEY_THEME_ID, "");
        if (mirrored != null && !mirrored.isEmpty()) return mirrored;
        String fromStatus = p.getString(KEY_SERVER_THEME_ID, "");
        if (fromStatus != null && !fromStatus.isEmpty()) return fromStatus;
        String inJson = lastStatus(context).optString("theme_id", "");
        return inJson == null || "null".equals(inJson) ? "" : inJson;
    }

    /**
     * The status path, naming this phone when it knows its own key so the server
     * can answer with the notices queued for it alone (MDM).
     *
     * Without a key the answer carries no notices at all: a notice aimed at one
     * phone must never be announced on another, and "not device-scoped" must not
     * read as "nothing waiting".
     */
    private static String statusPath(SharedPreferences p, String user) throws Exception {
        String path = "/api/screen-time/" + URLEncoder.encode(user, "UTF-8") + "/status";
        String key = p.getString(TokenBridgePlugin.KEY_DEVICE_KEY, null);
        if (key != null && !key.isEmpty()) {
            path += "?device_key=" + URLEncoder.encode(key, "UTF-8");
        }
        return path;
    }

    static JSONObject lastStatus(Context context) {
        try {
            return new JSONObject(prefs(context).getString(KEY_STATUS, "{}"));
        } catch (Exception e) {
            return new JSONObject();
        }
    }

    /** The device-scoped notices this phone has shown, so a re-poll does not repeat them. */
    static final String KEY_NOTICES_SHOWN = "guard_notices_shown";
    private static final int SHOWN_MAX = 50;

    /**
     * Show the notices the server queued for this one phone (MDM), then tell the
     * server they were shown so they stop coming.
     *
     * The ids are remembered here because the acknowledgement can fail: a server
     * that is briefly unreachable must not turn one queued notice into a
     * notification on every check-in. A notice whose acknowledgement never
     * arrives is shown once and left in the server's queue (the Devices page
     * still says it is waiting) until it expires.
     */
    private static void showQueuedNotices(Context context) {
        JSONArray notices = lastStatus(context).optJSONArray("notices");
        if (notices == null || notices.length() == 0) return;
        SharedPreferences p = prefs(context);
        Set<String> shown = new HashSet<>(p.getStringSet(KEY_NOTICES_SHOWN, new HashSet<>()));
        JSONArray fresh = new JSONArray();
        for (int i = 0; i < notices.length(); i++) {
            JSONObject n = notices.optJSONObject(i);
            if (n == null) continue;
            String id = n.optString("id", "");
            if (id.isEmpty() || shown.contains(id)) continue;
            GuardNotices.queued(context, n.optString("title", "Jarvis"), n.optString("body", ""),
                    n.optString("url", ""), n.optString("tag", ""));
            fresh.put(id);
        }
        if (fresh.length() == 0) return;
        if (!ackNotices(context, fresh)) return; // tried again on the next check-in
        for (int i = 0; i < fresh.length(); i++) shown.add(fresh.optString(i));
        if (shown.size() > SHOWN_MAX) shown.clear(); // the queue is the truth; this only stops a repeat
        p.edit().putStringSet(KEY_NOTICES_SHOWN, shown).apply();
    }

    /** Tell the server which queued notices this phone has shown. */
    private static boolean ackNotices(Context context, JSONArray ids) {
        String key = prefs(context).getString(TokenBridgePlugin.KEY_DEVICE_KEY, null);
        if (key == null || key.isEmpty()) return false;
        try {
            JSONObject body = new JSONObject().put("device_key", key).put("ids", ids);
            return request(context, "POST", "/api/mdm/devices/notices/ack", body.toString()) != null;
        } catch (Exception e) {
            return false;
        }
    }

    static boolean isProtected(Context context) {
        return lastStatus(context).optBoolean("protected", false);
    }

    /**
     * Whether the server's status has ever been read: it carries whether this is
     * a minor's phone. An answer, not a default, so the device-owner enforcement
     * (DeviceOwnerRules) never lifts protection on a phone that has not been told
     * anything yet.
     */
    static boolean statusKnown(Context context) {
        return lastStatus(context).has("protected");
    }

    /**
     * Locked now: the server said so and the lock has not run out since, or
     * bedtime or school time has started on the clock since the last status.
     *
     * When the status is stale (the server has not answered for
     * {@link #STATUS_FRESH_MS}) the cached offline schedule decides instead:
     * {@link GuardSchedule} evaluates the member's own bedtime/school windows
     * from the device's clock, so the phone still locks at bedtime and unlocks
     * at the window's end with no server. With no usable snapshot the phone
     * falls back to exactly the pre-snapshot logic - the server's last word
     * plus the clock - so a stale status can never drop a lock early. A
     * usage-shaped lock the server last announced (chores, or a limit with
     * its time still to run) keeps holding until the server can answer again
     * - counting minutes offline is not something this device can do
     * (docs/MDM.md). A parent's Bluetooth command, newer than the server's
     * last word, still wins over everything.
     */
    private static final class LockState {
        final boolean locked;
        final String reason;

        LockState(boolean locked, String reason) {
            this.locked = locked;
            this.reason = reason == null ? "" : reason;
        }
    }

    private static LockState unlocked() {
        return new LockState(false, "");
    }

    private static LockState locked(String reason) {
        return new LockState(true, reason);
    }

    static boolean isLocked(Context context) {
        return lockState(context).locked;
    }

    /**
     * The lock decision and its reason from one shared evaluation, so
     * lockReason mirrors isLocked's precedence exactly (offline parent
     * overlay, a stale paused server lock, a parent's granted_until, the
     * server's last word, the cached schedule and clock warnings).
     */
    static String lockReason(Context context) {
        LockState state = lockState(context);
        return state.locked ? state.reason : "";
    }

    private static LockState lockState(Context context) {
        JSONObject s = lastStatus(context);
        long now = serverNow(context);
        String serverReason = s.optString("reason", "");
        // A parent's command that reached this phone over Bluetooth, newer than the server's last word.
        Boolean offline = OfflineMode.overlayLock(context,
                prefs(context).getLong(KEY_STATUS_AT, 0L), serverReason, now);
        if (Boolean.TRUE.equals(offline)) {
            // An offline parent lock behaves like a parent's pause: it holds
            // until lifted or superseded by a newer server status.
            return locked("paused");
        }
        boolean offlineUnlock = Boolean.FALSE.equals(offline);
        boolean serverPaused = "paused".equals(serverReason);
        boolean pausedOverridden = offlineUnlock && serverPaused;
        boolean fresh = statusFresh(context);
        if (!pausedOverridden && serverPaused && serverLockHolds(s, now)) {
            // A stale server pause keeps precedence over the cached schedule.
            return locked("paused");
        }
        // A parent-given time stored in the cached status lifts bedtime, school
        // and chores while the status is stale (a pause still won above).
        if (!fresh && grantedUntilMs(context) > now) {
            return unlocked();
        }
        boolean serverLocked = s.optBoolean("locked", false) && !pausedOverridden;
        boolean clockLocked = LockWarning.lockedByClock(now, nextLockAt(context), nextLockReason(context));
        GuardSchedule.State st = fresh ? null : scheduleState(context);
        if (st == null) {
            if (!serverLocked) {
                return clockLocked ? locked(nextLockReason(context)) : unlocked();
            }
            return serverLockHolds(s, now) ? locked(serverReason) : unlocked();
        }
        if (st.locked) return locked(st.reason);
        if (serverLocked && serverLockHolds(s, now)) return locked(serverReason);
        if (usageLockHolds(context, now)) return locked(nextLockReason(context));
        return unlocked();
    }

    /** The server's clock (device clock corrected by the last bounded offset). */
    static long serverNow(Context context) {
        return System.currentTimeMillis() + clockOffsetMs(context);
    }

    /** The persisted granted_until (epoch ms), 0 when none. */
    static long grantedUntilMs(Context context) {
        return prefs(context).getLong(KEY_GRANTED_UNTIL, 0L);
    }

    /** The cached offline schedule evaluated at this instant, or null when there is none. */
    static GuardSchedule.State scheduleState(Context context) {
        GuardSchedule.Snapshot snap = scheduleSnapshot(context);
        return snap == null ? null
                : GuardSchedule.evaluate(snap, System.currentTimeMillis(), clockOffsetMs(context), java.time.ZoneId.systemDefault());
    }

    /**
     * The persisted correction for a skewed clock (epoch ms added to the device
     * clock, at most a day), set from the last snapshot's server time.
     */
    static long clockOffsetMs(Context context) {
        SharedPreferences p = prefs(context);
        long offset = p.getLong(KEY_CLOCK_OFFSET_MS, 0L);
        if (offset == 0L) return 0L;
        long at = p.getLong(KEY_CLOCK_OFFSET_AT, 0L);
        // An offset stamped in the future means the device clock moved back
        // since it was written (a time change): do not trust it.
        if (at > 0L && System.currentTimeMillis() < at) return 0L;
        return OfflineRules.boundedOffsetMs(offset, 0L);
    }

    /**
     * Forget the clock correction after a wall-clock or time-zone change: the
     * next status refresh or Bluetooth schedule recomputes it.
     */
    static void invalidateClockOffset(Context context) {
        prefs(context).edit()
                .remove(KEY_CLOCK_OFFSET_MS)
                .remove(KEY_CLOCK_OFFSET_AT)
                .apply();
    }

    /**
     * A schedule handed over Bluetooth (OfflineMode's receive path): stored at
     * once and evaluated with the clock correction it carried. It does not
     * touch the server status word; the server stays the authority when fresh.
     */
    static void applyBleSchedule(Context context, String schedJson, long offsetMs) throws Exception {
        if (GuardSchedule.parse(schedJson) == null) {
            throw new IllegalArgumentException("invalid schedule snapshot");
        }
        long now = System.currentTimeMillis();
        prefs(context).edit().putString(KEY_SCHEDULE, schedJson)
                .putLong(KEY_SCHEDULE_AT, now)
                .putLong(KEY_CLOCK_OFFSET_MS, OfflineRules.boundedOffsetMs(offsetMs, 0L))
                .putLong(KEY_CLOCK_OFFSET_AT, now)
                .apply();
    }

    /** The cached offline schedule snapshot, or null when never stored or unusable. */
    static GuardSchedule.Snapshot scheduleSnapshot(Context context) {
        return GuardSchedule.parse(prefs(context).getString(KEY_SCHEDULE, ""));
    }

    /** When the snapshot was stored (epoch ms), 0 when there is none. */
    static long scheduleStoredAt(Context context) {
        return prefs(context).getLong(KEY_SCHEDULE_AT, 0L);
    }

    /** Whether the server's status was read recently enough to stay the authority. */
    static boolean statusFresh(Context context) {
        long at = prefs(context).getLong(KEY_STATUS_AT, 0L);
        long now = System.currentTimeMillis();
        // A status stamped in the future (clock moved back) is not fresh.
        return at > 0 && now >= at && now - at <= STATUS_FRESH_MS;
    }

    /** Whether the server's own last word still holds a lock: indefinite, or its until is still ahead. */
    private static boolean serverLockHolds(JSONObject s, long now) {
        if (!s.optBoolean("locked", false)) return false;
        long until = epochMs(s.optString("until", ""));
        return until == 0L || now < until;
    }

    /**
     * Whether a usage-shaped lock the server last announced still holds: the
     * clock has passed its next-lock time and the reason is not one of the
     * scheduled windows (those are the schedule's own to end - a stale
     * "bedtime at 21:00" must not lock the phone at 07:00 the next morning).
     */
    private static boolean usageLockHolds(Context context, long now) {
        String reason = nextLockReason(context);
        return LockWarning.lockedByClock(now, nextLockAt(context), reason)
                && !"bedtime".equals(reason) && !"school".equals(reason);
    }

    /** When the phone next locks on its own (epoch ms), or 0 when nothing is coming. */
    static long nextLockAt(Context context) {
        return epochMs(lastStatus(context).optString("next_lock_at", ""));
    }

    static String nextLockReason(Context context) {
        String reason = lastStatus(context).optString("next_lock_reason", "");
        return "null".equals(reason) ? "" : reason;
    }

    /** The household day the status was for (YYYY-MM-DD). */
    static String statusDay(Context context) {
        return lastStatus(context).optString("day", "");
    }

    /** Minutes left today for each app with its own limit. */
    static Map<String, Integer> appMinutesLeft(Context context) {
        Map<String, Integer> out = new HashMap<>();
        JSONObject left = lastStatus(context).optJSONObject("app_minutes_left");
        if (left == null) return out;
        for (Iterator<String> it = left.keys(); it.hasNext(); ) {
            String pkg = it.next();
            out.put(pkg, left.optInt(pkg));
        }
        return out;
    }

    /** New apps wait for a parent's OK (the server's word; off until it has spoken). */
    static boolean installApprovalRequired(Context context) {
        // On until the server says otherwise: an app installed before this phone
        // has ever reached the server is held, not let through. A parent who
        // switches the rule off is believed on the next status.
        return lastStatus(context).optBoolean("install_approval", true);
    }

    /**
     * Whether a parent queued a remote wipe (Phase 12 MDM). The status carries
     * it; false unless one is live, so a stale flag can never erase the phone.
     */
    static boolean wipeRequested(Context context) {
        return lastStatus(context).optBoolean("wipe_requested", false);
    }

    /** The parents' answers on new apps: package to pending, approved or denied. */
    static Map<String, String> appApprovals(Context context) {
        return stringMap(lastStatus(context).optJSONObject("app_approvals"));
    }

    /** The parents' answers on app permissions: "package|group" to pending, approved or denied. */
    static Map<String, String> permissionApprovals(Context context) {
        return stringMap(lastStatus(context).optJSONObject("permission_approvals"));
    }

    /** The kinds of permission a parent approves first (camera, location, ...). */
    static Set<String> permissionGating(Context context) {
        return strings(lastStatus(context).optJSONArray("permission_gating"));
    }

    private static Map<String, String> stringMap(JSONObject o) {
        Map<String, String> out = new HashMap<>();
        if (o == null) return out;
        for (Iterator<String> it = o.keys(); it.hasNext(); ) {
            String key = it.next();
            out.put(key, o.optString(key));
        }
        return out;
    }

    /**
     * The apps on the phone when the guard first ran on it; set once, so an
     * app installed later is new. Returns the baseline.
     */
    static Set<String> installBaseline(Context context, Set<String> installedNow) {
        SharedPreferences p = prefs(context);
        Set<String> saved = p.getStringSet(KEY_INSTALL_BASELINE, null);
        if (saved != null) return new HashSet<>(saved);
        p.edit().putStringSet(KEY_INSTALL_BASELINE, new HashSet<>(installedNow)).apply();
        return new HashSet<>(installedNow);
    }

    /**
     * Ask a parent first: a new app ("app", package), a blocked app
     * ("app_unblock", package), an app's permission ("permission",
     * "package|group") or a blocked site ("site", domain). Call off the main
     * thread. Returns an error to show, or null.
     */
    static String askParent(Context context, String kind, String target, String label) {
        return askParent(context, kind, target, label, null);
    }

    static String askParent(Context context, String kind, String target, String label, String note) {
        return askParent(context, kind, target, label, note, null);
    }

    /**
     * The same, with the app's own profile (name, version, where it came from,
     * what it can reach, who signed it) so the parent is looking at the app
     * rather than at its package name. A profile the package manager could not
     * give is left out, never filled in with a guess.
     */
    static String askParent(Context context, String kind, String target, String label, String note,
                            JSONObject profile) {
        try {
            JSONObject body = new JSONObject();
            body.put("kind", kind);
            body.put("target", target);
            if (label != null && !label.isEmpty()) body.put("label", label);
            if (note != null && !note.trim().isEmpty()) body.put("note", note.trim());
            if (profile != null) body.put("profile", profile);
            HttpResult r = send(context, "POST", "/api/guard/requests", body.toString());
            if (r == null) return "No connection to Jarvis. Try again when the " + DeviceNoun.of(context) + " is online.";
            if (r.status == 200) return null;
            String detail = new JSONObject(r.body.isEmpty() ? "{}" : r.body).optString("detail", "");
            return detail.isEmpty() ? "That did not work." : detail;
        } catch (Exception e) {
            return "That did not work.";
        }
    }

    /**
     * The lock screen's "Ask for more time": a real request a parent answers,
     * with the reason the child typed. Off the main thread. Returns an error to
     * show, or null.
     */
    static String askMoreTime(Context context, int minutes, String note) {
        try {
            String day = statusDay(context);
            if (day == null || day.isEmpty()) day = java.time.LocalDate.now().toString();
            JSONObject body = new JSONObject();
            body.put("minutes", minutes);
            body.put("day", day);
            if (note != null && !note.trim().isEmpty()) body.put("note", note.trim());
            HttpResult r = send(context, "POST", "/api/screen-time/requests", body.toString());
            if (r == null) return "No connection to Jarvis. Try again when the " + DeviceNoun.of(context) + " is online.";
            if (r.status == 200) return null;
            String detail = new JSONObject(r.body.isEmpty() ? "{}" : r.body).optString("detail", "");
            return detail.isEmpty() ? "That did not work." : detail;
        } catch (Exception e) {
            return "That did not work.";
        }
    }

    /**
     * The lock screen's "Message a parent": a short chat message to them, sent
     * as this child in the family chat. Off the main thread. Returns an error to
     * show, or null.
     */
    static String messageParents(Context context, String text) {
        try {
            JSONObject body = new JSONObject();
            body.put("text", text == null ? "" : text.trim());
            HttpResult r = send(context, "POST", "/api/guard/message", body.toString());
            if (r == null) return "No connection to Jarvis. Try again when the " + DeviceNoun.of(context) + " is online.";
            if (r.status == 200) return null;
            String detail = new JSONObject(r.body.isEmpty() ? "{}" : r.body).optString("detail", "");
            return detail.isEmpty() ? "That did not work." : detail;
        } catch (Exception e) {
            return "That did not work.";
        }
    }

    static Set<String> alwaysAllowed(Context context) {
        return strings(lastStatus(context).optJSONArray("always_allowed"));
    }
    /** Apps blocked now (a parent switched them off, or their own minutes ran out). */
    static Set<String> blockedApps(Context context) {
        return strings(lastStatus(context).optJSONArray("blocked_apps"));
    }

    /** Apps a parent queued for remote uninstall on this phone. */
    static Set<String> uninstallApps(Context context) {
        return strings(lastStatus(context).optJSONArray("uninstall_apps"));
    }

    /** Apps a parent queued or pre-approved for installation on this phone. */
    static Set<String> installApps(Context context) {
        return strings(lastStatus(context).optJSONArray("install_apps"));
    }

    /** Whether COSU dedicated kiosk mode is enabled for this phone. */
    static boolean kioskMode(Context context) {
        return lastStatus(context).optBoolean("kiosk_mode", false);
    }

    /**
     * The parts of Jarvis a child may use while it is open from the lock
     * ({@code locked_sections}, in the server's order); empty when the server
     * has not said, and the web app then offers chat alone.
     */
    static java.util.List<String> lockedSections(Context context) {
        JSONArray list = lastStatus(context).optJSONArray("locked_sections");
        java.util.List<String> raw = new java.util.ArrayList<>();
        if (list != null) {
            for (int i = 0; i < list.length(); i++) raw.add(list.optString(i, ""));
        }
        return LockedJarvisRules.sections(raw);
    }

    /** Apps allowed alongside Jarvis and always_allowed when kiosk mode is on. */
    static Set<String> kioskApps(Context context) {
        return strings(lastStatus(context).optJSONArray("kiosk_apps"));
    }

    /**
     * The numbers a locked phone may still call (the parents', E.164; the
     * server's {@code lock_call_allow}). Emergency numbers always go through.
     */
    static Set<String> lockCallAllow(Context context) {
        return strings(lastStatus(context).optJSONArray("lock_call_allow"));
    }

    /** Extra packages to suspend while locked, on top of LockCommsRules' own lists. */
    static Set<String> lockSuspendApps(Context context) {
        return strings(lastStatus(context).optJSONArray("lock_suspend_apps"));
    }

    static boolean outgoingCallsBlocked(Context context) {
        return prefs(context).getBoolean(KEY_OUTGOING_CALLS_BLOCKED, false);
    }

    static void setOutgoingCallsBlocked(Context context, boolean blocked) {
        prefs(context).edit().putBoolean(KEY_OUTGOING_CALLS_BLOCKED, blocked).apply();
    }

    /** Packages Jarvis suspended on the last device-owner sync. */
    static Set<String> suspendedPackages(Context context) {
        Set<String> saved = prefs(context).getStringSet(KEY_SUSPENDED_PACKAGES, null);
        return saved == null ? new HashSet<String>() : new HashSet<>(saved);
    }

    static void setSuspendedPackages(Context context, Set<String> packages) {
        prefs(context).edit().putStringSet(KEY_SUSPENDED_PACKAGES, new HashSet<>(packages)).apply();
    }

    /** Packages suspended only for the screen-time lock's media stop (device owner). */
    static Set<String> lockMediaSuspendPackages(Context context) {
        Set<String> saved = prefs(context).getStringSet(KEY_LOCK_MEDIA_SUSPENDED, null);
        return saved == null ? new HashSet<String>() : new HashSet<>(saved);
    }

    static void setLockMediaSuspendPackages(Context context, Set<String> packages) {
        prefs(context).edit().putStringSet(KEY_LOCK_MEDIA_SUSPENDED, new HashSet<>(packages)).apply();
    }

    /** A JSON list of strings as a set (empty when missing). */
    static Set<String> strings(JSONArray list) {
        Set<String> out = new HashSet<>();
        if (list != null) {
            for (int i = 0; i < list.length(); i++) out.add(list.optString(i));
        }
        return out;
    }

    /** An ISO-8601 time from the server as epoch ms; 0 when empty or unreadable. */
    static long epochMs(String iso) {
        if (iso == null || iso.isEmpty() || "null".equals(iso)) return 0L;
        try {
            return java.time.OffsetDateTime.parse(iso).toInstant().toEpochMilli();
        } catch (Exception e) {
            return 0L;
        }
    }

    static boolean isUnlocked(Context context) {
        return System.currentTimeMillis() < prefs(context).getLong(KEY_UNLOCKED_UNTIL, 0L);
    }

    /**
     * Ask both parents to unlock this phone for {@code minutes}: they answer
     * Approve or Deny on their own phones, nothing is typed here. The hub binds
     * the request to this phone's registered key. Returns an error to show, or
     * null once the request is on its way ({@link #checkUnlockRequest} follows it).
     */
    static String askParentToUnlock(Context context, int minutes, String note) {
        String key = TokenBridgePlugin.prefs(context).getString(TokenBridgePlugin.KEY_DEVICE_KEY, "");
        if (key == null || key.isEmpty()) {
            return "This " + DeviceNoun.of(context) + " is not registered with Jarvis yet, so a parent cannot unlock it from their phone. Use a parent's offline code.";
        }
        try {
            JSONObject body = new JSONObject()
                    .put("minutes", minutes)
                    .put("device_key", key)
                    .put("note", note == null ? "" : note.trim())
                    .put("lock_reason", lastStatus(context).optString("reason", ""));
            HttpResult r = send(context, "POST", "/api/guard/unlock-requests", body.toString());
            if (r == null) return "No connection to Jarvis. Use a parent's offline code, or try again when the " + DeviceNoun.of(context) + " is online.";
            if (r.status != 200) {
                String detail = new JSONObject(r.body.isEmpty() ? "{}" : r.body).optString("detail", "");
                return detail.isEmpty() ? "The request did not go. Try again in a minute." : detail;
            }
            long id = UnlockAnswer.createdId(new JSONObject(r.body));
            prefs(context).edit().putLong(KEY_UNLOCK_REQUEST_ID, id).apply();
            return null;
        } catch (Exception e) {
            return "The request did not go. Try again in a minute.";
        }
    }

    /**
     * How this phone's unlock request stands, from the hub; null while there
     * is none or the hub did not answer. An approval (the hub's, for this
     * phone's own request) unlocks the phone until the hub's {@code until} and
     * keeps the parents' offline-code verifiers; any final answer ends the
     * request. A parent's pause given afterwards still locks the phone again
     * ({@link #refreshStatus}).
     */
    static UnlockAnswer checkUnlockRequest(Context context) {
        SharedPreferences p = prefs(context);
        long id = p.getLong(KEY_UNLOCK_REQUEST_ID, 0L);
        if (id == 0L) return null;
        try {
            String key = TokenBridgePlugin.prefs(context).getString(TokenBridgePlugin.KEY_DEVICE_KEY, "");
            String path = "/api/guard/unlock-requests/" + id + "?device_key=" + URLEncoder.encode(key == null ? "" : key, "UTF-8");
            HttpResult r = send(context, "GET", path, null);
            if (r == null) return null;
            if (r.status == 404) {
                p.edit().remove(KEY_UNLOCK_REQUEST_ID).apply();
                return UnlockAnswer.parse(new JSONObject().put("request", new JSONObject().put("id", id).put("status", UnlockAnswer.EXPIRED)), id);
            }
            if (r.status != 200) return null;
            UnlockAnswer answer;
            try {
                answer = UnlockAnswer.parse(new JSONObject(r.body), id);
            } catch (IllegalArgumentException bad) {
                // Never unlock on an answer that cannot be trusted; ask again.
                Log.w("JarvisGuard", "unlock request " + id + ": " + bad.getMessage() + "; not unlocked");
                p.edit().remove(KEY_UNLOCK_REQUEST_ID).apply();
                return null;
            }
            if (UnlockAnswer.PENDING.equals(answer.status)) return answer;
            SharedPreferences.Editor edit = p.edit().remove(KEY_UNLOCK_REQUEST_ID);
            if (UnlockAnswer.APPROVED.equals(answer.status)) {
                edit.putLong(KEY_UNLOCKED_UNTIL, answer.untilMs);
                if (answer.offlineCodes != null) edit.putString(KEY_OFFLINE_CODES, answer.offlineCodes.toString());
            }
            edit.apply();
            return answer;
        } catch (Exception e) {
            return null;
        }
    }

    /**
     * A parent's offline code, typed with no connection. Five wrong codes wait
     * ten minutes. A good code lifts the guard for ten
     * minutes and the parents are told once the phone is back online.
     * Returns an error to show, or null.
     */
    static String offlineUnlock(Context context, String code) {
        SharedPreferences p = prefs(context);
        long now = System.currentTimeMillis();
        java.util.List<Long> fails = new java.util.ArrayList<>();
        for (String t : p.getString(KEY_OFFLINE_FAILS, "").split(",")) {
            try {
                long at = Long.parseLong(t.trim());
                if (now - at < OFFLINE_WAIT_MS) fails.add(at);
            } catch (NumberFormatException ignored) {
                // empty or damaged entry
            }
        }
        if (fails.size() >= OFFLINE_MAX_FAILS) return "Too many tries. Wait ten minutes, then try again.";
        JSONArray codes;
        try {
            codes = new JSONArray(p.getString(KEY_OFFLINE_CODES, "[]"));
        } catch (Exception e) {
            codes = new JSONArray();
        }
        if (codes.length() == 0) {
            return "No offline code is set up on this " + DeviceNoun.of(context) + " yet. It arrives the next time this " + DeviceNoun.of(context) + " is online, once a parent has set one in Jarvis.";
        }
        for (int i = 0; i < codes.length(); i++) {
            JSONObject c = codes.optJSONObject(i);
            if (c != null && OfflineCode.matches(code, c.optString("salt"), c.optInt("iterations"), c.optString("hash"))) {
                p.edit()
                        .putLong(KEY_UNLOCKED_UNTIL, now + 10 * 60_000L)
                        .putString(KEY_OFFLINE_FAILS, "")
                        .putString(KEY_OFFLINE_PARENT, c.optString("parent", ""))
                        .putBoolean(KEY_OFFLINE_REPORT_DUE, true)
                        .apply();
                GuardLockLog.noteOfflineUnlock(context);
                reportOfflineUnlockIfDue(context);
                return null;
            }
        }
        fails.add(now);
        StringBuilder joined = new StringBuilder();
        for (Long at : fails) joined.append(joined.length() == 0 ? "" : ",").append(at);
        p.edit().putString(KEY_OFFLINE_FAILS, joined.toString()).apply();
        return "That code is not right.";
    }

    /** An offline unlock is never silent: tell the parents as soon as the server answers. */
    static void reportOfflineUnlockIfDue(Context context) {
        if (!prefs(context).getBoolean(KEY_OFFLINE_REPORT_DUE, false)) return;
        new Thread(() -> {
            try {
                JSONObject body = new JSONObject();
                body.put("event", "offline_unlock");
                String parent = prefs(context).getString(KEY_OFFLINE_PARENT, "");
                if (parent != null && !parent.isEmpty()) body.put("detail", parent);
                HttpResult r = send(context, "POST", "/api/guard/tamper", body.toString());
                if (r != null && r.status == 200) {
                    prefs(context).edit().putBoolean(KEY_OFFLINE_REPORT_DUE, false)
                            .remove(KEY_OFFLINE_PARENT).apply();
                }
            } catch (Exception ignored) {
                // Still offline: the next status refresh tries again.
            }
        }).start();
    }

    /** Sites visited and blocked since the last report, onto the activity feed (parents only). */
    static void reportWeb(Context context, java.util.Map<String, int[]> counts) {
        new Thread(() -> {
            for (java.util.Map.Entry<String, int[]> e : counts.entrySet()) {
                try {
                    JSONObject body = new JSONObject();
                    body.put("feature", "web");
                    body.put("item", e.getKey());
                    body.put("event", e.getValue()[1] > 0 ? "blocked" : "visit");
                    JSONObject detail = new JSONObject();
                    detail.put("visits", e.getValue()[0]);
                    detail.put("blocked", e.getValue()[1]);
                    body.put("detail", detail);
                    send(context, "POST", "/api/activity", body.toString());
                } catch (Exception ignored) {
                    // Best effort: a missed batch is not retried.
                }
            }
        }).start();
    }

    /** Whether the parents switched the web filter on for this phone. */
    static boolean webFilterWanted(Context context) {
        JSONObject rules = lastStatus(context).optJSONObject("rules");
        JSONObject wf = rules == null ? null : rules.optJSONObject("web_filter");
        return wf != null && wf.optBoolean("enabled", false);
    }

    /** The parent's content-monitoring mode for this phone ("all", "severe" or "off"). */
    static String monitoringMode(Context context) {
        JSONObject rules = lastStatus(context).optJSONObject("rules");
        String mode = rules == null ? "" : rules.optString("monitoring", "");
        return mode.isEmpty() ? "severe" : mode;
    }

    /** Whether photo and video safety scanning is enabled (Bark-style). */
    static boolean photoScanEnabled(Context context) {
        JSONObject rules = lastStatus(context).optJSONObject("rules");
        if (rules == null) return true;
        return rules.optBoolean("photo_scan", true);
    }

    /** Configured OS update policy type: default, automatic, windowed, postpone. */
    static String osUpdatePolicyType(Context context) {
        JSONObject status = lastStatus(context);
        JSONObject oup = status.optJSONObject("os_update_policy");
        if (oup == null) {
            JSONObject rules = status.optJSONObject("rules");
            if (rules != null) oup = rules.optJSONObject("os_update_policy");
        }
        return oup != null ? oup.optString("policy", DeviceOwnerRules.UPDATE_POLICY_DEFAULT) : DeviceOwnerRules.UPDATE_POLICY_DEFAULT;
    }

    /** Maintenance window start minute from midnight (0-1440), or null if not windowed. */
    static Integer osUpdateWindowStart(Context context) {
        JSONObject status = lastStatus(context);
        JSONObject oup = status.optJSONObject("os_update_policy");
        if (oup == null) {
            JSONObject rules = status.optJSONObject("rules");
            if (rules != null) oup = rules.optJSONObject("os_update_policy");
        }
        if (oup != null && oup.has("window_start_min") && !oup.isNull("window_start_min")) {
            return oup.optInt("window_start_min");
        }
        return null;
    }

    /** Maintenance window end minute from midnight (0-1440), or null if not windowed. */
    static Integer osUpdateWindowEnd(Context context) {
        JSONObject status = lastStatus(context);
        JSONObject oup = status.optJSONObject("os_update_policy");
        if (oup == null) {
            JSONObject rules = status.optJSONObject("rules");
            if (rules != null) oup = rules.optJSONObject("os_update_policy");
        }
        if (oup != null && oup.has("window_end_min") && !oup.isNull("window_end_min")) {
            return oup.optInt("window_end_min");
        }
        return null;
    }

    /** Whether always-on VPN lockdown is requested. */
    static boolean vpnLockdown(Context context) {
        JSONObject status = lastStatus(context);
        if (status.optBoolean("vpn_lockdown", false)) return true;
        JSONObject rules = status.optJSONObject("rules");
        if (rules != null && rules.optBoolean("vpn_lockdown", false)) return true;
        JSONObject wf = rules == null ? null : rules.optJSONObject("web_filter");
        return wf != null && wf.optBoolean("lockdown", false);
    }

    /** Configured Wi-Fi networks for household child devices. */
    static JSONArray wifiNetworks(Context context) {
        JSONObject status = lastStatus(context);
        JSONArray arr = status.optJSONArray("wifi_networks");
        if (arr != null) return arr;
        JSONObject rules = status.optJSONObject("rules");
        return rules != null ? rules.optJSONArray("wifi_networks") : null;
    }

    /** Trusted CA certificates provisioned for household child devices. */
    static JSONArray caCerts(Context context) {
        JSONObject status = lastStatus(context);
        JSONArray arr = status.optJSONArray("ca_certs");
        if (arr != null) return arr;
        JSONObject rules = status.optJSONObject("rules");
        return rules != null ? rules.optJSONArray("ca_certs") : null;
    }

    /** Post a social/chat notification from a watched minor's phone onto the activity feed. */
    static void reportSocialNotification(Context context, String pkg, String label, String sender, String text, long at) {
        try {
            JSONObject body = new JSONObject();
            body.put("feature", "social");
            body.put("item", label == null || label.isEmpty() ? pkg : label);
            body.put("event", "notification");
            JSONObject detail = new JSONObject();
            detail.put("package", pkg);
            if (sender != null && !sender.isEmpty()) detail.put("sender", sender);
            detail.put("body", text);
            // When it arrived on the phone (epoch ms), so one held in the outbox
            // while offline is filed at its own time, not the upload's.
            if (at > 0) detail.put("at", at);
            body.put("detail", detail);
            // Kept on the phone until the server takes it (it used to be lost
            // whenever the phone was offline).
            ActivityOutbox.add(context, body);
        } catch (Exception ignored) {
            // Notification monitoring never blocks the phone.
        }
    }

    /**
     * Send one downscaled photo or video frame to the server's scanner.
     * Returns the HTTP status (0 when there was no connection), so the
     * collector can retry on a network failure but pass over an item the
     * server will never accept.
     */
    static int uploadMediaScan(Context context, String mediaType, String fileName, String thumbnailB64) {
        return uploadMediaScan(context, mediaType, fileName, thumbnailB64, null);
    }

    /**
     * The same, carrying what the phone knows about the message the picture came
     * in: who sent it, whether the child sent or received it, the app, and the
     * words that came with it. A picture of a bruise from a friend and the same
     * picture in a threatening thread are not the same thing, and the server can
     * only tell them apart if it is told.
     */
    static int uploadMediaScan(Context context, String mediaType, String fileName, String thumbnailB64,
                               JSONObject metadata) {
        if (!photoScanEnabled(context)) return 204;
        // The server said the check cannot run yet (its vision model's computer is
        // off): hold every photo check until the time it gave, without asking.
        // 503 here means "keep it and try later", exactly as the server's would.
        if (System.currentTimeMillis() < prefs(context).getLong(KEY_MEDIA_SCAN_PAUSED_UNTIL, 0L)) return 503;
        try {
            JSONObject body = new JSONObject();
            body.put("media_type", mediaType);
            body.put("file_name", fileName);
            body.put("image_b64", thumbnailB64);
            if (metadata != null) body.put("metadata", metadata);
            HttpResult r = send(context, "POST", "/api/guardian/media/scan", body.toString(), MEDIA_SCAN_READ_TIMEOUT_MS);
            if (r != null && r.status == 503) {
                prefs(context).edit().putLong(KEY_MEDIA_SCAN_PAUSED_UNTIL,
                        MediaScanOutbox.pausedUntil(System.currentTimeMillis(), r.body)).apply();
            }
            return r == null ? 0 : r.status;
        } catch (Exception e) {
            // Best effort: media scanning never blocks the phone.
            return 0;
        }
    }

    /**
     * Send one recorded voice message to be transcribed and scanned. Returns the
     * HTTP status (0 when there was no connection) so the caller keeps it, and
     * holds every later clip after a 503 the way the photo check does.
     */
    static int uploadAudioScan(Context context, String fileName, String mimeType, String audioB64,
                               JSONObject metadata) {
        if (!isProtected(context)) return 204; // an adult's voice notes are never read
        if (System.currentTimeMillis() < prefs(context).getLong(KEY_AUDIO_SCAN_PAUSED_UNTIL, 0L)) return 503;
        try {
            JSONObject body = new JSONObject();
            body.put("file_name", fileName);
            body.put("mime_type", mimeType);
            body.put("audio_b64", audioB64);
            if (metadata != null) body.put("metadata", metadata);
            HttpResult r = send(context, "POST", "/api/guardian/audio/scan", body.toString(), AUDIO_SCAN_READ_TIMEOUT_MS);
            if (r != null && r.status == 503) {
                prefs(context).edit().putLong(KEY_AUDIO_SCAN_PAUSED_UNTIL,
                        MediaScanOutbox.pausedUntil(System.currentTimeMillis(), r.body)).apply();
            }
            return r == null ? 0 : r.status;
        } catch (Exception e) {
            // Best effort: a voice note never blocks the phone.
            return 0;
        }
    }

    /**
     * Video call checks and the Video calls block as the server resolved them
     * ({@code video_calls} in the status; services/common/video_calls.py).
     * Nothing is watched before the server has said, or with monitoring off.
     */
    static VideoCallRules.Settings videoCalls(Context context) {
        JSONObject status = lastStatus(context);
        JSONObject v = status.optJSONObject("video_calls");
        if (v == null) return VideoCallRules.Settings.off();
        boolean scan = v.optBoolean("scan", false) && !"off".equals(monitoringMode(context));
        Map<String, java.util.List<String>> browsers = new HashMap<>();
        JSONObject b = v.optJSONObject("browsers");
        if (b != null) {
            Iterator<String> keys = b.keys();
            while (keys.hasNext()) {
                String pkg = keys.next();
                JSONArray ids = b.optJSONArray(pkg);
                java.util.List<String> list = new java.util.ArrayList<>();
                if (ids != null) {
                    for (int i = 0; i < ids.length(); i++) list.add(ids.optString(i));
                }
                browsers.put(pkg, list);
            }
        }
        return new VideoCallRules.Settings(scan, v.optBoolean("block", false),
                v.optLong("interval_s", 45) * 1000L, v.optInt("max_frames", 20),
                strings(v.optJSONArray("apps")), new java.util.ArrayList<>(strings(v.optJSONArray("sites"))), browsers);
    }

    /** The video-call sites the web filter blocks now (none while the Video calls switch is off). */
    static Set<String> videoCallBlockedSites(Context context) {
        VideoCallRules.Settings s = videoCalls(context);
        return s.block ? new HashSet<>(s.sites) : new HashSet<String>();
    }

    static final String KEY_VIDEO_CAPTURE = "guard_video_capture";
    /** Photo checks wait until this time (epoch ms) after the server answered 503 with retry_after_s. */
    static final String KEY_MEDIA_SCAN_PAUSED_UNTIL = "guard_media_scan_paused_until";
    /** The same for voice-message transcription, which has its own, slower answer. */
    static final String KEY_AUDIO_SCAN_PAUSED_UNTIL = "guard_audio_scan_paused_until";

    /**
     * How the last video call screenshot went ("ok", or why it failed), and
     * when, for the parents' Devices section: a check that cannot work says
     * so instead of quietly doing nothing.
     */
    static void setVideoCaptureState(Context context, String state) {
        prefs(context).edit().putString(KEY_VIDEO_CAPTURE, state + "|" + System.currentTimeMillis()).apply();
    }

    static String videoCaptureState(Context context) {
        return prefs(context).getString(KEY_VIDEO_CAPTURE, "");
    }

    /**
     * Send one downscaled screenshot from a video call to the same scanner
     * photos use, tagged with the call. Not retried: a frame lives only in
     * memory and is dropped after this.
     */
    static int uploadVideoCallFrame(Context context, String b64, VideoCallRules.Call call, String appLabel,
                                    int frameIndex) {
        try {
            JSONObject meta = new JSONObject();
            meta.put("feature", "video_call");
            meta.put("app", appLabel == null ? "" : appLabel);
            meta.put("package", call.source.pkg);
            meta.put("site", call.source.site);
            meta.put("call_id", call.id);
            meta.put("call_started_at", java.time.OffsetDateTime.ofInstant(
                    java.time.Instant.ofEpochMilli(call.startedAt), java.time.ZoneId.systemDefault()).toString());
            meta.put("frame_index", frameIndex);
            JSONObject body = new JSONObject();
            body.put("media_type", "video_call");
            body.put("file_name", "video-call-" + frameIndex + ".jpg");
            body.put("image_b64", b64);
            body.put("metadata", meta);
            // While the server has asked photo checks to wait, a frame is not sent at all:
            // it lives only in memory, and a call must not hammer a check that cannot run.
            if (System.currentTimeMillis() < prefs(context).getLong(KEY_MEDIA_SCAN_PAUSED_UNTIL, 0L)) return 503;
            HttpResult r = send(context, "POST", "/api/guardian/media/scan", body.toString());
            return r == null ? 0 : r.status;
        } catch (Exception e) {
            return 0;
        }
    }

    /** Tell the parents protection changed. Kept until the server takes it (see {@link #flushTamper}). */
    static void reportTamper(Context context, String event) {
        reportTamper(context, event, null);
    }

    /**
     * Tell the parents protection changed or was worked around, with an
     * optional detail (the app or Private DNS host). The report is kept on the
     * phone and sent now if it can be, else after the next good status: a
     * report from a phone that is offline, or just starting, is not lost.
     */
    @android.annotation.SuppressLint("ApplySharedPref") // the report must be on disk before the guard may stop
    static void reportTamper(Context context, String event, String detail) {
        // An attempt (opening the screens that uninstall Jarvis or change
        // Private DNS) is covered every time, but the parents hear of it at
        // most once per ATTEMPT_REPORT_GAP_MS: one child poking at Settings
        // sent them 29 notices in two hours.
        if (event.endsWith("_attempt")) {
            long now = System.currentTimeMillis();
            String at = KEY_ATTEMPT_REPORTED_PREFIX + event;
            if (now - prefs(context).getLong(at, 0L) < ATTEMPT_REPORT_GAP_MS) return;
            prefs(context).edit().putLong(at, now).apply();
        }
        JSONObject item;
        try {
            item = new JSONObject().put("event", event);
            if (detail != null && !detail.isEmpty()) item.put("detail", detail);
            // Which of the child's devices it was, for the father's Devices section.
            String deviceKey = TokenBridgePlugin.prefs(context).getString(TokenBridgePlugin.KEY_DEVICE_KEY, "");
            if (deviceKey != null && !deviceKey.isEmpty()) item.put("device_key", deviceKey);
        } catch (Exception e) {
            return; // A report we cannot build is not kept; the guard itself keeps working.
        }
        String key = item.toString();
        synchronized (TAMPER_LOCK) {
            JSONArray pending = pendingTamper(context);
            for (int i = 0; i < pending.length(); i++) {
                JSONObject o = pending.optJSONObject(i);
                if (o != null && key.equals(o.toString())) {
                    pending = null;
                    break;
                }
            }
            if (pending != null) {
                if (pending.length() >= TAMPER_QUEUE_MAX) pending.remove(0);
                pending.put(item);
                // commit, not apply: the guard may be stopping (onUnbind) and the report must outlive it.
                prefs(context).edit().putString(KEY_TAMPER_PENDING, pending.toString()).commit();
            }
        }
        new Thread(() -> flushTamper(context)).start();
    }

    /**
     * Send the kept tamper reports; each leaves the queue once the server took
     * it. Off the main thread. The queue lock is held only to read and write
     * prefs, never across the network.
     */
    static void flushTamper(Context context) {
        if (!FLUSHING.compareAndSet(false, true)) return;
        try {
            JSONArray pending;
            synchronized (TAMPER_LOCK) {
                pending = pendingTamper(context);
            }
            Set<String> sent = new HashSet<>();
            for (int i = 0; i < pending.length(); i++) {
                JSONObject item = pending.optJSONObject(i);
                if (item == null) continue;
                try {
                    HttpResult r = send(context, "POST", "/api/guard/tamper", item.toString());
                    // 422: the server does not know this event (an older server); dropping it beats retrying forever.
                    if (r != null && (r.status == 200 || r.status == 422)) sent.add(item.toString());
                } catch (Exception ignored) {
                    // Offline: kept for the next try.
                }
            }
            if (sent.isEmpty()) return;
            synchronized (TAMPER_LOCK) {
                JSONArray now = pendingTamper(context);
                JSONArray left = new JSONArray();
                for (int i = 0; i < now.length(); i++) {
                    JSONObject item = now.optJSONObject(i);
                    if (item != null && !sent.contains(item.toString())) left.put(item);
                }
                prefs(context).edit().putString(KEY_TAMPER_PENDING, left.toString()).apply();
            }
        } finally {
            FLUSHING.set(false);
        }
    }

    private static JSONArray pendingTamper(Context context) {
        try {
            return new JSONArray(prefs(context).getString(KEY_TAMPER_PENDING, "[]"));
        } catch (Exception e) {
            return new JSONArray();
        }
    }

    /** The ways around the web filter the parents were last told about (FilterBypass condition keys). */
    static Set<String> bypassReported(Context context) {
        return new HashSet<>(prefs(context).getStringSet(KEY_BYPASS_REPORTED, new HashSet<>()));
    }

    static void setBypassReported(Context context, Set<String> conditions) {
        prefs(context).edit().putStringSet(KEY_BYPASS_REPORTED, new HashSet<>(conditions)).apply();
    }

    /** When the guard last put Android's VPN consent prompt in front of the child (epoch ms). */
    static long lastFilterPrompt(Context context) {
        return prefs(context).getLong(KEY_FILTER_PROMPT_AT, 0L);
    }

    static void setLastFilterPrompt(Context context, long at) {
        prefs(context).edit().putLong(KEY_FILTER_PROMPT_AT, at).apply();
    }

    /** Android's boot counter at the guard's last run on this phone (0: never recorded). */
    static int lastGuardBoot(Context context) {
        return prefs(context).getInt(KEY_GUARD_BOOT, 0);
    }

    static void setLastGuardBoot(Context context, int boot) {
        prefs(context).edit().putInt(KEY_GUARD_BOOT, boot).apply();
    }

    private static String request(Context context, String method, String path, String json) throws Exception {
        HttpResult r = send(context, method, path, json);
        return r != null && r.status == 200 ? r.body : null;
    }

    static final class HttpResult {
        final int status;
        final String body;

        HttpResult(int status, String body) {
            this.status = status;
            this.body = body;
        }
    }

    static final int READ_TIMEOUT_MS = 15_000;
    /**
     * A photo check runs the vision model, which may first have to be loaded
     * back onto the server's card: about 25 s, plus 10 s to answer. The server
     * gives the model 60 s, so the phone waits a little longer than that. Every
     * caller is off the main thread (the scan worker, or its own thread).
     */
    static final int MEDIA_SCAN_READ_TIMEOUT_MS = 75_000;
    /**
     * Whisper on the server's CPUs takes far longer than a vision answer and has
     * no model to load onto the card first: the server gives it 180 s (a minute
     * of speech is normal), so the phone waits a little longer still.
     */
    static final int AUDIO_SCAN_READ_TIMEOUT_MS = 200_000;

    /** Null when the phone has no credentials yet. Also used for the crash SOS ({@link CrashAlert}). */
    static HttpResult send(Context context, String method, String path, String json) throws Exception {
        return send(context, method, path, json, READ_TIMEOUT_MS);
    }

    static HttpResult send(Context context, String method, String path, String json, int readTimeoutMs)
            throws Exception {
        SharedPreferences p = prefs(context);
        String token = p.getString(TokenBridgePlugin.KEY_API_KEY, null);
        String server = p.getString(TokenBridgePlugin.KEY_SERVER_URL, null);
        if (token == null || server == null) return null;
        HttpURLConnection conn = (HttpURLConnection) new URL(server.replaceAll("/+$", "") + path).openConnection();
        try {
            conn.setRequestMethod(method);
            conn.setConnectTimeout(10_000);
            conn.setReadTimeout(readTimeoutMs);
            conn.setRequestProperty("Authorization", "Bearer " + token);
            if (json != null) {
                conn.setDoOutput(true);
                conn.setRequestProperty("Content-Type", "application/json");
                try (OutputStream os = conn.getOutputStream()) {
                    os.write(json.getBytes(StandardCharsets.UTF_8));
                }
            }
            int status = conn.getResponseCode();
            InputStream in = status >= 400 ? conn.getErrorStream() : conn.getInputStream();
            String body = "";
            if (in != null) {
                try (InputStream s = in; ByteArrayOutputStream out = new ByteArrayOutputStream()) {
                    byte[] buf = new byte[4096];
                    int n;
                    while ((n = s.read(buf)) > 0) out.write(buf, 0, n);
                    body = out.toString("UTF-8");
                }
            }
            // A refused key is forgotten; the guard keeps enforcing its last known status.
            SignInReset.check(context, status, body, token);
            return new HttpResult(status, body);
        } finally {
            conn.disconnect();
        }
    }
}
