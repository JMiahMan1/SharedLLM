package com.jarvisos.app;

import android.Manifest;
import android.content.Context;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.database.Cursor;
import android.net.Uri;
import android.provider.CallLog;
import android.provider.ContactsContract;
import android.util.Log;

import com.jarvisos.app.widgets.WidgetApi;

import org.json.JSONObject;

/**
 * Calls and text messages to the activity feed, from native code so they are
 * collected while the app is closed ({@link CommsSyncWorker}) as well as while
 * it is open (the WebView asks through {@code Comms.syncNow}).
 *
 * The WebView used to read them on a timer while Jarvis was open, newest
 * first and at most 200 at a time, and moved its cursor before anything was
 * uploaded: an upload that failed lost those calls for good, and on a busy
 * day the oldest rows past the 200 were skipped for good. Here rows are read
 * oldest first, each is posted, and the cursor (time, then row id, so two
 * rows in the same millisecond are not skipped) moves past a row only once
 * the server took it. A failure stops the run; the next one starts there.
 */
final class CommsCollector {
    private static final String TAG = "CommsCollector";
    static final String PREFS = "jarvis_comms";
    // The time cursors are the ones CommsPlugin used, so an update carries on
    // where the WebView collector left off.
    static final String KEY_CALLS = "last_calls_ts";
    static final String KEY_SMS = "last_sms_ts";
    static final String KEY_CALLS_ID = "last_calls_id";
    static final String KEY_SMS_ID = "last_sms_id";
    static final String KEY_MMS = "last_mms_ts";
    static final String KEY_MMS_ID = "last_mms_id";
    /** MMS address types: who sent it, and who it went to. */
    static final int MMS_FROM = 137;
    static final int MMS_TO = 151;
    /** The most rows one run sends per kind; the rest follow on the next run. */
    static final int RUN_LIMIT = 200;
    /** How far back the very first run looks. */
    static final long FIRST_RUN_WINDOW_MS = 7L * 24 * 60 * 60 * 1000;
    /** Clock skew allowance: rows up to this many ms in the future are accepted. */
    static final long FUTURE_SKEW_MS = 5L * 60 * 1000;

    private CommsCollector() {}

    static boolean hasPerm(Context context, String perm) {
        return context.checkSelfPermission(perm) == PackageManager.PERMISSION_GRANTED;
    }

    /** One pass over new calls and texts. Returns how many of each were sent. */
    static synchronized JSONObject run(Context context) {
        Context app = context.getApplicationContext();
        cursorWasReset = false;
        JSONObject out = new JSONObject();
        int calls = 0;
        int sms = 0;
        int smsSkipped = 0;
        int mmsSkipped = 0;
        int callsSkipped = 0;
        boolean ok = true;
        // How this run went, for the parents' health report (CollectorStatus):
        // a run that silently did nothing is what hid a stopped phone before.
        String outcome = "ok";
        String message;
        Exception failure = null;
        WidgetApi.ensureCredentials(app);
        String key = WidgetApi.apiKey(app);
        boolean callPerm = hasPerm(app, Manifest.permission.READ_CALL_LOG);
        boolean smsPerm = hasPerm(app, Manifest.permission.READ_SMS);
        if (key == null || key.isEmpty()) {
            outcome = "signed_out";
            message = "Not signed in on this phone";
        } else {
            try {
                if (callPerm) {
                    int[] callResult = sendCalls(app);
                    calls = callResult[0];
                    callsSkipped = callResult[1];
                }
                if (smsPerm) {
                    int[] smsResult = sendSms(app);
                    sms = smsResult[0];
                    smsSkipped = smsResult[1];
                    int[] mmsResult = sendMms(app);
                    sms += mmsResult[0];
                    mmsSkipped = mmsResult[1];
                    // After the store is read, so a text that is there is not
                    // also posted from its notification.
                    sms += ChatMessageLog.flush(app);
                }
                // Voice notes a notification gave us while the transcriber was
                // unavailable are kept app-private; this is the comms pass that
                // sends them. Never able to fail the upload above.
                try {
                    AudioMessageScan.drain(app);
                } catch (Exception e) {
                    Log.w(TAG, "audio outbox drain skipped: " + e.getMessage());
                }
            } catch (Exception e) {
                // Offline or a server error: the cursor stays on the first
                // row not taken, and the next run starts there.
                ok = false;
                outcome = "upload_failed";
                failure = e;
                Log.w(TAG, "comms upload stopped: " + e.getMessage());
            }
            if (ok && !callPerm && !smsPerm) outcome = "no_permission";
            // WidgetApi.problem words the failure (never the response body or a row).
            if (failure != null) {
                message = "Upload stopped: " + WidgetApi.problem(failure);
            } else if ("no_permission".equals(outcome)) {
                message = "Call log and SMS permissions are off";
            } else {
                int totalSkipped = smsSkipped + mmsSkipped + callsSkipped;
                StringBuilder msg = new StringBuilder();
                msg.append(calls).append(" calls, ").append(sms).append(" texts sent");
                if (totalSkipped > 0) msg.append(" (").append(totalSkipped).append(" not delivered, skipped)");
                if (cursorWasReset) msg.append(". Cursor was in the future and was reset");
                if (rewindPending) msg.append(". Re-read from an earlier time, as the server asked");
                // RCS sent messages are not visible (no notification is posted when the user sends an RCS message).
                msg.append(". Chat (RCS) messages: only received ones are visible");
                message = msg.toString();
            }
        }
        // Signed out or without either permission nothing is collected: that
        // counts as stopped, so the parents see why.
        CollectorStatus.record(app, "comms", "ok".equals(outcome), outcome, message);
        if ("ok".equals(outcome)) rewindPending = false;
        try {
            out.put("ok", ok);
            out.put("outcome", outcome);
            out.put("calls", calls);
            out.put("sms", sms);
        } catch (Exception ignored) {
            // A JSONObject with plain keys does not throw.
        }
        return out;
    }

    private static SharedPreferences prefs(Context context) {
        return context.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
    }

    /**
     * Heals a cursor that has drifted into the future (e.g. a queued/scheduled
     * message advanced it). Returns the healed cursor value (ms for SMS/calls,
     * seconds for MMS if {@code isMms} is true).
     */
    /** Set when this run moved a cursor back from the future; reported in the status. */
    private static boolean cursorWasReset = false;

    /** The id of the last re-read request this phone applied (applyRewind). */
    static final String KEY_REWIND_ID = "rewind_applied_id";
    /** Set when a re-read request moved the cursors back; reported in the next status. */
    private static boolean rewindPending = false;

    /**
     * The server's request to re-read calls and texts from {@code sinceMs}
     * (the answer to the health report, DeviceHealth): after an outage the
     * server had answered "kept" while losing them. Cursors only move back,
     * never forward, and each request is applied once (by its id). The server
     * drops what it already has, so a re-read only fills the gap. Returns true
     * when the cursors moved and a comms run should follow.
     */
    static synchronized boolean applyRewind(Context context, JSONObject request) {
        if (request == null) return false;
        String id = request.optString("id", "");
        long sinceMs = request.optLong("since_ms", 0L);
        if (id.isEmpty() || sinceMs <= 0L) return false;
        SharedPreferences prefs = prefs(context.getApplicationContext());
        if (id.equals(prefs.getString(KEY_REWIND_ID, ""))) return false;
        long calls = prefs.getLong(KEY_CALLS, 0L);
        long sms = prefs.getLong(KEY_SMS, 0L);
        long mms = prefs.getLong(KEY_MMS, 0L);
        SharedPreferences.Editor ed = prefs.edit().putString(KEY_REWIND_ID, id);
        boolean moved = false;
        if (rewoundCursor(calls, sinceMs, false) != calls) {
            ed.putLong(KEY_CALLS, rewoundCursor(calls, sinceMs, false)).putLong(KEY_CALLS_ID, 0L);
            moved = true;
        }
        if (rewoundCursor(sms, sinceMs, false) != sms) {
            ed.putLong(KEY_SMS, rewoundCursor(sms, sinceMs, false)).putLong(KEY_SMS_ID, 0L);
            moved = true;
        }
        if (rewoundCursor(mms, sinceMs, true) != mms) {
            ed.putLong(KEY_MMS, rewoundCursor(mms, sinceMs, true)).putLong(KEY_MMS_ID, 0L);
            moved = true;
        }
        ed.apply();
        if (moved) {
            rewindPending = true;
            Log.i(TAG, "Re-reading calls and texts from an earlier time, as the server asked");
        }
        return moved;
    }

    /**
     * The cursor a re-read from {@code sinceMs} leaves: the earlier of the two.
     * A cursor of 0 (never run) stays 0, so the first-run window still applies.
     * MMS cursors are in seconds.
     */
    static long rewoundCursor(long cursor, long sinceMs, boolean isMms) {
        if (cursor <= 0L || sinceMs <= 0L) return cursor;
        long since = isMms ? sinceMs / 1000L : sinceMs;
        return Math.min(cursor, since);
    }

    private static long healCursor(long cursor, boolean isMms) {
        long healed = healedCursor(cursor, isMms, System.currentTimeMillis());
        if (healed != cursor) {
            Log.w(TAG, "Cursor reset from the future (" + (isMms ? "mms" : "sms/calls") + ")");
            // The server drops what it already has (each row's id), so re-reading
            // the week only fills the gap.
            cursorWasReset = true;
        }
        return healed;
    }

    /**
     * A cursor more than FUTURE_SKEW_MS ahead of {@code nowMs} goes back to the
     * first-run window; any other is kept. MMS cursors are in seconds.
     */
    static long healedCursor(long cursor, boolean isMms, long nowMs) {
        long cursorMs = isMms ? cursor * 1000L : cursor;
        if (cursorMs <= nowMs + FUTURE_SKEW_MS) return cursor;
        long healed = nowMs - FIRST_RUN_WINDOW_MS;
        return isMms ? healed / 1000L : healed;
    }

    /** Inbox (1) and sent (2) are delivered; drafts, outbox, failed and queued are not. */
    static boolean isDelivered(int box) {
        return box == 1 || box == 2;
    }

    private static int[] sendCalls(Context app) throws Exception {
        SharedPreferences prefs = prefs(app);
        long lastAt = healCursor(prefs.getLong(KEY_CALLS, 0L), false);
        long lastId = prefs.getLong(KEY_CALLS_ID, 0L);
        // If we healed the cursor, persist the healed value so we don't re-heal next run.
        if (lastAt != prefs.getLong(KEY_CALLS, 0L)) {
            prefs.edit().putLong(KEY_CALLS, lastAt).putLong(KEY_CALLS_ID, 0L).apply();
            lastId = 0L;
        }
        lastAt = startFrom(lastAt);
        String[] projection = {
            CallLog.Calls._ID, CallLog.Calls.NUMBER, CallLog.Calls.CACHED_NAME,
            CallLog.Calls.TYPE, CallLog.Calls.DATE, CallLog.Calls.DURATION,
        };
        int sent = 0;
        int skipped = 0;
        long nowMs = System.currentTimeMillis() + FUTURE_SKEW_MS;
        try (Cursor c = app.getContentResolver().query(
                CallLog.Calls.CONTENT_URI, projection, after(CallLog.Calls.DATE, CallLog.Calls._ID),
                afterArgs(lastAt, lastId), CallLog.Calls.DATE + " ASC, " + CallLog.Calls._ID + " ASC")) {
            while (c != null && c.moveToNext() && sent < RUN_LIMIT) {
                long id = c.getLong(c.getColumnIndexOrThrow(CallLog.Calls._ID));
                long at = c.getLong(c.getColumnIndexOrThrow(CallLog.Calls.DATE));
                if (at > nowMs) {
                    skipped++;
                    continue;
                }
                String number = orEmpty(c.getString(c.getColumnIndexOrThrow(CallLog.Calls.NUMBER)));
                String name = orEmpty(c.getString(c.getColumnIndexOrThrow(CallLog.Calls.CACHED_NAME)));
                if (name.isEmpty()) name = contactName(app, number);
                String direction = callDirection(c.getInt(c.getColumnIndexOrThrow(CallLog.Calls.TYPE)));
                JSONObject detail = new JSONObject()
                    .put("number", number).put("direction", direction).put("at", at).put("source", "phone")
                    .put("id", id);
                JSONObject body = new JSONObject()
                    .put("feature", "calls").put("event", "call")
                    .put("item", name.isEmpty() ? number : name)
                    .put("duration_s", c.getLong(c.getColumnIndexOrThrow(CallLog.Calls.DURATION)))
                    .put("detail", detail);
                postOrSkip(app, body);
                prefs.edit().putLong(KEY_CALLS, at).putLong(KEY_CALLS_ID, id).apply();
                sent++;
            }
        }
        return new int[] {sent, skipped};
    }

    private static int[] sendSms(Context app) throws Exception {
        SharedPreferences prefs = prefs(app);
        long lastAt = healCursor(prefs.getLong(KEY_SMS, 0L), false);
        long lastId = prefs.getLong(KEY_SMS_ID, 0L);
        if (lastAt != prefs.getLong(KEY_SMS, 0L)) {
            prefs.edit().putLong(KEY_SMS, lastAt).putLong(KEY_SMS_ID, 0L).apply();
            lastId = 0L;
        }
        lastAt = startFrom(lastAt);
        // Only inbox (1) and sent (2) are real messages; see the loop.
        String[] projection = {"_id", "address", "body", "date", "type"};
        int sent = 0;
        int skipped = 0;
        long nowMs = System.currentTimeMillis() + FUTURE_SKEW_MS;
        try (Cursor c = app.getContentResolver().query(
                Uri.parse("content://sms"), projection, after("date", "_id"),
                afterArgs(lastAt, lastId), "date ASC, _id ASC")) {
            while (c != null && c.moveToNext() && sent < RUN_LIMIT) {
                long id = c.getLong(c.getColumnIndexOrThrow("_id"));
                long at = c.getLong(c.getColumnIndexOrThrow("date"));
                int type = c.getInt(c.getColumnIndexOrThrow("type"));
                // Drafts, outbox, failed and queued/scheduled rows are not
                // delivered messages. They never move the cursor: a scheduled
                // text dated tomorrow would otherwise hide every real text until
                // then, and a queued one that sends later would be lost.
                if (!isDelivered(type)) {
                    skipped++;
                    continue;
                }
                if (at > nowMs) {
                    skipped++;
                    continue;
                }
                String number = orEmpty(c.getString(c.getColumnIndexOrThrow("address")));
                String name = contactName(app, number);
                String direction = smsDirection(type);
                JSONObject detail = new JSONObject()
                    .put("number", number)
                    .put("body", orEmpty(c.getString(c.getColumnIndexOrThrow("body"))))
                    .put("direction", direction).put("at", at).put("source", "phone").put("id", id);
                JSONObject body = new JSONObject()
                    .put("feature", "sms").put("event", "message")
                    .put("item", name.isEmpty() ? number : name)
                    .put("detail", detail);
                postOrSkip(app, body);
                prefs.edit().putLong(KEY_SMS, at).putLong(KEY_SMS_ID, id).apply();
                sent++;
            }
        }
        return new int[] {sent, skipped};
    }

    /**
     * Picture and group messages (MMS), which Android keeps apart from plain
     * texts: only content://sms was read, so a group chat or a photo with a
     * caption never reached the family. Each goes up as a text, with its
     * words (every text part joined) and who it was from or to; a group
     * names everyone in it. MMS times are in seconds, so the cursor is too.
     */
    private static int[] sendMms(Context app) throws Exception {
        SharedPreferences prefs = prefs(app);
        long lastAt = healCursor(prefs.getLong(KEY_MMS, 0L), true);
        if (lastAt == 0L) lastAt = startFrom(0L) / 1000L;
        long lastId = prefs.getLong(KEY_MMS_ID, 0L);
        if (lastAt != prefs.getLong(KEY_MMS, 0L)) {
            prefs.edit().putLong(KEY_MMS, lastAt).putLong(KEY_MMS_ID, 0L).apply();
            lastId = 0L;
        }
        lastAt = startFrom(lastAt * 1000L) / 1000L;
        // Only inbox (1) and sent (2) are real messages; see the loop.
        String[] projection = {"_id", "date", "msg_box"};
        int sent = 0;
        int skipped = 0;
        long nowSec = (System.currentTimeMillis() + FUTURE_SKEW_MS) / 1000L;
        try (Cursor c = app.getContentResolver().query(
                Uri.parse("content://mms"), projection, after("date", "_id"),
                afterArgs(lastAt, lastId), "date ASC, _id ASC")) {
            while (c != null && c.moveToNext() && sent < RUN_LIMIT) {
                long id = c.getLong(c.getColumnIndexOrThrow("_id"));
                long at = c.getLong(c.getColumnIndexOrThrow("date"));
                int msgBox = c.getInt(c.getColumnIndexOrThrow("msg_box"));
                // Not delivered (draft, outbox, failed, queued): never moves the cursor.
                if (!isDelivered(msgBox)) {
                    skipped++;
                    continue;
                }
                if (at > nowSec) {
                    skipped++;
                    continue;
                }
                String direction = smsDirection(msgBox);
                String text = mmsText(app, id);
                java.util.List<String> people = mmsPeople(app, id, "out".equals(direction) ? MMS_TO : MMS_FROM);
                java.util.List<String> names = new java.util.ArrayList<>();
                for (String number : people) {
                    String name = contactName(app, number);
                    names.add(name.isEmpty() ? number : name);
                }
                JSONObject detail = new JSONObject()
                    .put("number", people.isEmpty() ? "" : people.get(0))
                    .put("body", text)
                    .put("direction", direction).put("at", at * 1000L).put("source", "phone").put("mms", true)
                    .put("id", id);
                if (people.size() > 1) detail.put("group", new org.json.JSONArray(names));
                JSONObject body = new JSONObject()
                    .put("feature", "sms").put("event", "message")
                    .put("item", groupLabel(names))
                    .put("detail", detail);
                postOrSkip(app, body);
                // What the message itself says about its pictures and voice notes:
                // who sent it, which way it went, the group, and its words. A photo
                // with "look at this" means something the photo alone does not.
                JSONObject mmsMeta = new JSONObject()
                    .put("source", "mms")
                    .put("direction", direction)
                    .put("contact", groupLabel(names))
                    .put("number", people.isEmpty() ? "" : people.get(0))
                    .put("message_key", "mms:" + id)
                    .put("sent_at", at * 1000L);
                if (people.size() > 1) mmsMeta.put("group", new org.json.JSONArray(names));
                if (!text.isEmpty()) {
                    mmsMeta.put("message_text", text.length() > 500 ? text.substring(0, 500) : text);
                }
                prefs.edit().putLong(KEY_MMS, at).putLong(KEY_MMS_ID, id).apply();
                sent++;
                // A picture message is also a picture on the phone: sample its
                // photo/video parts for the family's safety scanner. Never
                // allowed to break the message upload.
                PhotoScan.scanMms(app, id, mmsMeta);
                // A recorded one is a message no text filter can read.
                AudioMessageScan.scanMms(app, id, mmsMeta);
            }
        }
        return new int[] {sent, skipped};
    }

    /** The words of an MMS: every text/plain part, in order. A photo alone has none. */
    private static String mmsText(Context app, long id) {
        StringBuilder out = new StringBuilder();
        try (Cursor c = app.getContentResolver().query(Uri.parse("content://mms/part"),
                new String[] {"_id", "ct", "text"}, "mid = ?", new String[] {String.valueOf(id)}, "_id ASC")) {
            while (c != null && c.moveToNext()) {
                if (!"text/plain".equals(c.getString(c.getColumnIndexOrThrow("ct")))) continue;
                String part = c.getString(c.getColumnIndexOrThrow("text"));
                if (part == null || part.isEmpty()) continue;
                if (out.length() > 0) out.append('\n');
                out.append(part);
            }
        } catch (Exception e) {
            Log.w(TAG, "mms text unreadable: " + e.getMessage());
        }
        return out.toString();
    }

    /** The numbers of one address type (sender or recipients) of an MMS. */
    private static java.util.List<String> mmsPeople(Context app, long id, int type) {
        java.util.List<String> out = new java.util.ArrayList<>();
        try (Cursor c = app.getContentResolver().query(Uri.parse("content://mms/" + id + "/addr"),
                new String[] {"address", "type"}, null, null, null)) {
            while (c != null && c.moveToNext()) {
                if (c.getInt(c.getColumnIndexOrThrow("type")) != type) continue;
                String number = orEmpty(c.getString(c.getColumnIndexOrThrow("address")));
                if (!number.isEmpty() && !"insert-address-token".equals(number) && !out.contains(number)) out.add(number);
            }
        } catch (Exception e) {
            Log.w(TAG, "mms addresses unreadable: " + e.getMessage());
        }
        return out;
    }

    /** "Mom", or "Mom, Leo and 2 others" for a group. */
    static String groupLabel(java.util.List<String> names) {
        if (names.isEmpty()) return "";
        if (names.size() == 1) return names.get(0);
        if (names.size() == 2) return names.get(0) + " and " + names.get(1);
        int others = names.size() - 2;
        return names.get(0) + ", " + names.get(1) + " and " + others + (others == 1 ? " other" : " others");
    }

    /**
     * Post one row. A row the server refuses outright (a 4xx other than
     * 401/403/404) is logged and passed over, so one odd row cannot pin the
     * cursor forever; anything else (offline, a 5xx, signed out) throws and
     * the run stops on that row.
     */
    private static void postOrSkip(Context app, JSONObject body) throws Exception {
        try {
            WidgetApi.post(app, "/api/activity", body);
        } catch (IllegalStateException e) {
            String msg = e.getMessage() == null ? "" : e.getMessage();
            if (msg.startsWith("HTTP 4") && !msg.startsWith("HTTP 401") && !msg.startsWith("HTTP 403")
                    && !msg.startsWith("HTTP 404")) {
                Log.w(TAG, "activity refused, skipped: " + msg);
                return;
            }
            throw e;
        }
    }

    /** Rows after the cursor: a later time, or the same time and a later id. */
    static String after(String dateColumn, String idColumn) {
        return dateColumn + " > ? OR (" + dateColumn + " = ? AND " + idColumn + " > ?)";
    }

    static String[] afterArgs(long at, long id) {
        String a = String.valueOf(at);
        return new String[] {a, a, String.valueOf(id)};
    }

    /** Where the first run starts: a week back, not the whole history. */
    static long startFrom(long cursor) {
        return cursor == 0L ? System.currentTimeMillis() - FIRST_RUN_WINDOW_MS : cursor;
    }

    private static String orEmpty(String s) {
        return s == null ? "" : s;
    }

    static String callDirection(int type) {
        switch (type) {
            case CallLog.Calls.INCOMING_TYPE: return "in";
            case CallLog.Calls.OUTGOING_TYPE: return "out";
            case CallLog.Calls.MISSED_TYPE: return "missed";
            case CallLog.Calls.REJECTED_TYPE: return "rejected";
            case CallLog.Calls.VOICEMAIL_TYPE: return "voicemail";
            case CallLog.Calls.BLOCKED_TYPE: return "blocked";
            default: return "unknown";
        }
    }

    static String smsDirection(int type) {
        switch (type) {
            case 1: return "in";     // inbox
            case 2: return "out";    // sent
            case 3: return "draft";
            case 4: return "outbox";
            case 5: return "failed";
            case 6: return "queued";
            default: return "unknown";
        }
    }

    private static String contactName(Context context, String number) {
        if (number.isEmpty() || !hasPerm(context, Manifest.permission.READ_CONTACTS)) return "";
        try (Cursor c = context.getContentResolver().query(
                Uri.withAppendedPath(ContactsContract.PhoneLookup.CONTENT_FILTER_URI, Uri.encode(number)),
                new String[] {ContactsContract.PhoneLookup.DISPLAY_NAME}, null, null, null)) {
            if (c != null && c.moveToFirst()) return orEmpty(c.getString(0));
        } catch (Exception e) {
            // Best effort only: the number is shown instead.
        }
        return "";
    }
}
