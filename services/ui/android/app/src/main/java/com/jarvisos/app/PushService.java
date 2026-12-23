package com.jarvisos.app;

import android.app.Notification;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.ServiceInfo;
import android.net.ConnectivityManager;
import android.net.Network;
import android.os.Build;
import android.os.IBinder;
import android.util.Base64;
import android.util.Log;
import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.net.HttpURLConnection;
import java.net.SocketTimeoutException;
import java.net.URL;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import org.json.JSONObject;

/**
 * Every Jarvis notification and every UnifiedPush message for this phone,
 * over one connection and with no outside push service: the gateway's
 * {@code GET /api/push/stream}, ntfy's line-delimited JSON for the person's
 * topic plus the {@code up*} topics registered from this device
 * (docs/PUSH.md).
 *
 * Jarvis notices go to {@link PushNotifier}; messages on an {@code up*} topic
 * go to the app that registered it ({@link UnifiedPushDistributor}). After a
 * drop the stream reconnects with backoff and asks for {@code since} the last
 * message read, so nothing in ntfy's cache is missed. Each time the stream
 * opens, this device's UnifiedPush registrations are checked against the
 * gateway's.
 *
 * While the server says the stream is unavailable (ntfy down or not set up),
 * Jarvis notices come from the outbox long poll instead ({@link PushFallback})
 * and the stream is tried again every few minutes. UnifiedPush messages only
 * travel on the stream.
 *
 * A change of API key or server reconnects at once, so the stream never runs
 * on the previous account's credentials.
 *
 * A foreground service because nothing else may keep a connection open once
 * the app is closed; its notice is the hidden {@link BackgroundNotice}.
 * Credentials come from TokenBridge's prefs, as for location sharing.
 */
public class PushService extends Service {
    private static final String TAG = "PushService";
    private static final int SERVICE_NOTIFICATION_ID = 0x10C1;
    private static final String ACTION_STOP = "stop";
    private static final String ACTION_RECONNECT = "reconnect";
    /** ntfy sends a keepalive every 45 s; silence for longer means a dead link. */
    private static final int READ_TIMEOUT_MS = 120_000;
    private static final long MIN_BACKOFF_MS = 2_000L;
    private static final long MAX_BACKOFF_MS = 5 * 60_000L;
    private static final long UNAUTHORISED_WAIT_MS = 5 * 60_000L;
    /** The long poll's cursor from earlier builds, which kept it in another form. */
    private static final String RETIRED_CURSOR = "chat_notify_cursor";

    private volatile boolean running = false;
    private volatile boolean reconnectNow = false;
    private volatile HttpURLConnection current;
    /** Reading the outbox long poll because the stream is unavailable. */
    private boolean polling = false;
    /** While polling, when the stream is tried again; 0 tries it now. */
    private volatile long streamRetryAt = 0L;
    /** When the stream last showed it was working, or 0. */
    private long streamHealthyAt = 0L;
    /** Notices the long poll showed, so the stream's replay does not repeat them. */
    private final PushFallback.Shown polled = new PushFallback.Shown();
    private final Object pause = new Object();
    private Thread worker;
    private ConnectivityManager.NetworkCallback networkCallback;

    public static void start(Context context) {
        SharedPreferences p = TokenBridgePlugin.prefs(context);
        if (p.getString(TokenBridgePlugin.KEY_API_KEY, null) == null) return;
        UnifiedPushDistributor.setEnabled(context, true);
        Intent intent = new Intent(context, PushService.class);
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                context.startForegroundService(intent);
            } else {
                context.startService(intent);
            }
        } catch (Exception e) {
            // Background-start restrictions: the next time the app opens starts it.
            Log.w(TAG, "could not start: " + e.getMessage());
        }
    }

    public static void stop(Context context) {
        LocalTimerStore.clearServerReachable(context);
        FindPhoneService.stop(context);
        PushNotifier.clearConversations();
        command(context, ACTION_STOP);
    }

    /**
     * Open the stream again at once, so it covers a newly registered topic or
     * runs on newly saved credentials. While polling, the stream is tried now.
     */
    static void reconnect(Context context) {
        command(context, ACTION_RECONNECT);
    }

    private static void command(Context context, String action) {
        try {
            context.startService(new Intent(context, PushService.class).setAction(action));
        } catch (Exception e) {
            Log.w(TAG, "could not send " + action + ": " + e.getMessage());
        }
    }

    /** Checks for a new APK while the service runs, so a deploy reaches the phone unattended. */
    private java.util.concurrent.ScheduledExecutorService updates;
    /** Retries queued local-timer callbacks while the stream is healthy. */
    private java.util.concurrent.ScheduledExecutorService timerSync;

    @Override
    public void onCreate() {
        super.onCreate();
        PushNotifier.ensureChannels(this);
        TokenBridgePlugin.prefs(this).edit().remove(RETIRED_CURSOR).apply();
        watchNetwork();
        updates = java.util.concurrent.Executors.newSingleThreadScheduledExecutor();
        updates.scheduleWithFixedDelay(
            () -> NativeUpdater.maybeCheck(this, NativeUpdater.CHECK_EVERY_MS - 60_000L),
            1, NativeUpdater.CHECK_EVERY_MS / 60_000L, java.util.concurrent.TimeUnit.MINUTES);
        timerSync = java.util.concurrent.Executors.newSingleThreadScheduledExecutor();
        timerSync.scheduleWithFixedDelay(() -> {
            try {
                if (LocalTimerStore.pendingCount(this) > 0 && LocalTimerStore.serverReachable(this)) {
                    retryTimerCallbacks();
                }
            } catch (Exception ignored) {
                // The next tick tries again.
            }
        }, 30, 60, java.util.concurrent.TimeUnit.SECONDS);
    }

    private void retryTimerCallbacks() {
        new Thread(() -> LocalTimerStore.retryPendingSync(this), "timer-sync").start();
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        String action = intent != null ? intent.getAction() : null;
        if (ACTION_STOP.equals(action)) {
            shutDown();
            stopForeground(true);
            stopSelf();
            return START_NOT_STICKY;
        }
        if (ACTION_RECONNECT.equals(action) && worker != null && worker.isAlive()) {
            reconnectNow = true;
            streamRetryAt = 0L;
            dropConnection();
            wake();
            return START_STICKY;
        }
        startForegroundCompat();
        if (worker == null || !worker.isAlive()) {
            running = true;
            worker = new Thread(this::loop, "push-stream");
            worker.start();
        }
        return START_STICKY;
    }

    private void loop() {
        long backoffMs = MIN_BACKOFF_MS;
        while (running) {
            SharedPreferences p = TokenBridgePlugin.prefs(this);
            String token = p.getString(TokenBridgePlugin.KEY_API_KEY, null);
            String server = p.getString(TokenBridgePlugin.KEY_SERVER_URL, null);
            if (token == null || server == null || token.isEmpty() || server.isEmpty()) {
                Log.i(TAG, "signed out; stopping");
                running = false;
                LocalTimerStore.clearServerReachable(this);
                stopSelf();
                return;
            }
            String base = server.endsWith("/") ? server.substring(0, server.length() - 1) : server;
            if (polling && System.currentTimeMillis() < streamRetryAt) {
                backoffMs = poll(p, base, token, backoffMs);
                continue;
            }
            HttpURLConnection conn = null;
            try {
                String since = p.getString(TokenBridgePlugin.KEY_PUSH_SINCE, "");
                String url = base + PushGateway.STREAM
                        + (since.isEmpty() ? "" : "?since=" + URLEncoder.encode(since, "UTF-8"));
                conn = (HttpURLConnection) new URL(url).openConnection();
                conn.setConnectTimeout(15_000);
                conn.setReadTimeout(READ_TIMEOUT_MS);
                conn.setRequestProperty("Authorization", "Bearer " + token);
                conn.setRequestProperty("X-Device-Id", PushGateway.deviceId(this));
                conn.setRequestProperty("Accept", "application/x-ndjson");
                current = conn;
                int status = conn.getResponseCode();
                if (status == 401 || status == 403) {
                    if (SignInReset.isKeyRefusal(status, SignInReset.errorBody(conn))) {
                        // The server refused the key itself: this stream cannot come back
                        // until somebody signs in again, so forget the key and stop. The
                        // WebView clears its own copy on its next refused request.
                        Log.w(TAG, "the server refused the key; stopping");
                        PushNotifier.clearAll(this);
                        LocalTimerStore.clearServerReachable(this);
                        // After clearAll, so the sign-in notice it posts stays on screen.
                        SignInReset.keyRejected(this, token);
                        running = false;
                        stopSelf();
                        return;
                    }
                    // A 403, or a 401 that is not a refusal of our key: keep the key, try later.
                    Log.w(TAG, "not authorised (" + status + "), key not refused; retrying in 5 min");
                    sleep(UNAUTHORISED_WAIT_MS);
                    continue;
                }
                if (PushFallback.streamUnavailable(status)) {
                    startPolling(p, status);
                    continue;
                }
                if (status != 200) throw new Exception("HTTP " + status);
                streamOpened(p);
                BufferedReader in = new BufferedReader(
                        new InputStreamReader(conn.getInputStream(), StandardCharsets.UTF_8));
                String line;
                while (running && (line = in.readLine()) != null) {
                    PushEvent event = PushEvent.parse(line);
                    if (event == null) continue;
                    streamHealthyAt = System.currentTimeMillis();
                    markServerReachable();
                    if (event.isLiveness()) backoffMs = MIN_BACKOFF_MS;
                    if (!event.isMessage()) continue;
                    handle(event);
                    if (!event.id.isEmpty()) p.edit().putString(TokenBridgePlugin.KEY_PUSH_SINCE, event.id).apply();
                }
                // The server ended the stream (a deploy, a proxy timeout): come straight back.
                in.close();
                LocalTimerStore.clearServerReachable(this);
                backoffMs = MIN_BACKOFF_MS;
                if (!reconnectNow) sleep(MIN_BACKOFF_MS);
            } catch (Exception e) {
                LocalTimerStore.clearServerReachable(this);
                if (!running) return;
                if (reconnectNow) {
                    Log.i(TAG, "reconnecting for new registrations");
                } else {
                    String why = e instanceof SocketTimeoutException ? "no keepalive" : e.getMessage();
                    Log.w(TAG, "stream lost (" + why + "); retry in " + (backoffMs / 1000) + "s");
                    sleep(backoffMs);
                    backoffMs = Math.min(backoffMs * 2, MAX_BACKOFF_MS);
                }
            } finally {
                current = null;
                reconnectNow = false;
                if (conn != null) conn.disconnect();
            }
        }
    }

    /**
     * The stream answered: polling (if it was) ends, and this device's
     * UnifiedPush registrations are checked against the gateway's.
     */
    private void streamOpened(SharedPreferences p) {
        streamHealthyAt = System.currentTimeMillis();
        markServerReachable();
        if (p.contains(TokenBridgePlugin.KEY_POLL_CURSOR)) {
            p.edit().remove(TokenBridgePlugin.KEY_POLL_CURSOR).apply();
        }
        if (polling) {
            polling = false;
            Log.i(TAG, "push stream is back; long poll ended");
        }
        // A dropped stream may have left timer callbacks queued; deliver them now.
        retryTimerCallbacks();
        UnifiedPushDistributor.reconcile(getApplicationContext());
    }

    /**
     * The server cannot stream right now: read the outbox long poll until the
     * next try. The poll starts from when the stream last worked, so notices
     * made in between are not missed; with no such moment in this run the
     * cursor saved by an earlier poll is kept, and with none the gateway
     * answers at once with a cursor of its own. The stream later resumes from
     * its own last message, so ntfy replays what it kept meanwhile
     * (UnifiedPush messages among it) and {@link #polled} skips the notices
     * the poll already showed.
     */
    private void startPolling(SharedPreferences p, int status) {
        if (!polling) {
            polling = true;
            if (streamHealthyAt > 0) {
                p.edit().putString(TokenBridgePlugin.KEY_POLL_CURSOR,
                        PushFallback.outboxCursor(streamHealthyAt)).apply();
            }
            Log.w(TAG, "push stream unavailable (HTTP " + status + "); long polling until it is back");
        }
        streamRetryAt = System.currentTimeMillis() + PushFallback.STREAM_RETRY_MS;
    }

    /** One long poll of the outbox. Returns the backoff for the next failure. */
    private long poll(SharedPreferences p, String base, String token, long backoffMs) {
        HttpURLConnection conn = null;
        try {
            String cursor = p.getString(TokenBridgePlugin.KEY_POLL_CURSOR, "");
            String url = base + PushFallback.WAIT + "?timeout=" + PushFallback.WAIT_SECONDS
                    + "&since=" + URLEncoder.encode(cursor, "UTF-8");
            conn = (HttpURLConnection) new URL(url).openConnection();
            conn.setConnectTimeout(15_000);
            conn.setReadTimeout(PushFallback.WAIT_READ_TIMEOUT_MS);
            conn.setRequestProperty("Authorization", "Bearer " + token);
            conn.setRequestProperty("Accept", "application/json");
            current = conn;
            int status = conn.getResponseCode();
            if (status == 401 && SignInReset.isKeyRefusal(status, SignInReset.errorBody(conn))) {
                // The key was refused: forget it, and the loop stops on finding no key.
                Log.w(TAG, "long poll: the server refused the key; stopping");
                SignInReset.keyRejected(this, token);
                return backoffMs;
            }
            if (status == 401 || status == 403) {
                Log.w(TAG, "not authorised (" + status + "); retrying in 5 min");
                sleep(UNAUTHORISED_WAIT_MS);
                return backoffMs;
            }
            if (status != 200) throw new Exception("HTTP " + status);
            // The outbox answers: a firing announced while the stream was down
            // still reaches the phone, so the local timers stay quiet and let
            // the server's notice ring ({@link LocalTimerStore}).
            markServerReachable();
            PushFallback.Answer answer = PushFallback.parse(read(conn), cursor);
            for (PushNotice notice : answer.notices) {
                if (polled.add(notice.id)) show(notice);
            }
            if (!answer.cursor.equals(cursor)) {
                p.edit().putString(TokenBridgePlugin.KEY_POLL_CURSOR, answer.cursor).apply();
            }
            return MIN_BACKOFF_MS;
        } catch (Exception e) {
            LocalTimerStore.clearServerReachable(this);
            if (!running || reconnectNow) return backoffMs;
            Log.w(TAG, "long poll failed (" + e.getMessage() + "); retry in " + (backoffMs / 1000) + "s");
            sleep(backoffMs);
            return Math.min(backoffMs * 2, MAX_BACKOFF_MS);
        } finally {
            current = null;
            reconnectNow = false;
            if (conn != null) conn.disconnect();
        }
    }

    private static String read(HttpURLConnection conn) throws Exception {
        StringBuilder sb = new StringBuilder();
        try (BufferedReader in = new BufferedReader(
                new InputStreamReader(conn.getInputStream(), StandardCharsets.UTF_8))) {
            String line;
            while ((line = in.readLine()) != null) sb.append(line);
        }
        return sb.toString();
    }

    private void handle(PushEvent event) {
        try {
            if (event.isUnifiedPush()) {
                byte[] body = event.base64
                        ? Base64.decode(event.message, Base64.DEFAULT)
                        : event.message.getBytes(StandardCharsets.UTF_8);
                UnifiedPushDistributor.deliver(this, event.topic, body, event.id);
                return;
            }
            PushNotice notice = PushNotice.parse(event.message);
            if (notice == null) notice = PushNotice.plain(event.id, event.title, event.message);
            if (polled.contains(notice.id)) return;
            show(notice);
        } catch (Exception e) {
            // One bad message must not end the stream.
            Log.w(TAG, "could not handle message " + event.id + ": " + e.getMessage());
        }
    }

    /** A Jarvis notice from the stream or the long poll. */
    private void show(PushNotice notice) {
        try {
            if (notice.isFindPhone()) {
                // The service posts its own ongoing notification with Stop.
                FindPhoneService.start(this);
                return;
            }
            if (notice.isTimerSync()) {
                // Data-only: a timer changed on the server. Keep the local
                // schedule in step so it still rings when the hub cannot
                // announce it, and show nothing.
                LocalTimerStore.apply(this, notice.timerJson);
                LocalTimerAlarms.reschedule(this);
                return;
            }
            if (notice.isRingEnded()) {
                // Data-only: Stop or Snooze was pressed on some device. End that ring here too.
                AlarmRings.endedElsewhere(this, notice.timerId, notice.occurrence);
                return;
            }
            if (notice.isAlarmRing()) {
                if (!notice.timerId.isEmpty() && LocalTimerRules.dueMsFromIso(notice.occurrence) > 0) {
                    // The phone most likely rings this already, or has answered it; if the alarm was
                    // set too late to reach its own schedule, this notice starts it.
                    JSONObject again = new JSONObject(notice.snoozeParams());
                    AlarmRings.offer(this, new AlarmRings.Ring(notice.timerId, notice.occurrence, notice.timerId,
                            notice.occurrence, again.optString("title", notice.title),
                            again.optString("type", notice.kind), notice.snoozeMinutes, again,
                            System.currentTimeMillis()));
                    return;
                }
                FindPhoneService.startAlarm(this, notice.title, notice.body);
            }
            if (notice.isScreenTimeRefresh()) {
                // Data-only: a parent changed this member's screen time. Re-read now, show nothing.
                GuardService.refreshNow();
                return;
            }
            // Auto drop-in on: answer the family call by itself instead of ringing.
            if (DropInCall.maybeAutoJoin(this, notice)) return;
            PushNotifier.show(this, notice);
            if (notice.isScreenTime()) {
                // A parent's lock or unlock takes effect at once, not within the minute.
                if (notice.isPauseNotice()) {
                    GuardApi.clearUnlock(this);
                }
                GuardService.refreshNow();
            }
        } catch (Exception e) {
            // One bad notice must not end the stream or the poll.
            Log.w(TAG, "could not show notice " + notice.id + ": " + e.getMessage());
        }
    }

    /**
     * Note that the server just carried something (a stream line, an opened
     * stream, an outbox answer): while this stays fresh a timer whose moment
     * arrives rings through the server's own firing notice instead of the
     * device's local ring ({@link LocalTimerStore#serverReachable}).
     */
    private void markServerReachable() {
        LocalTimerStore.markServerReachable(this);
    }

    /** Waits, unless a reconnect request or a returning network ends the wait early. */
    private void sleep(long ms) {
        synchronized (pause) {
            if (reconnectNow) return;
            try {
                pause.wait(ms);
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
                running = false;
            }
        }
    }

    private void wake() {
        synchronized (pause) {
            pause.notifyAll();
        }
    }

    private void dropConnection() {
        HttpURLConnection conn = current;
        if (conn != null) {
            // Unblocks the read on the worker thread; disconnect may touch the network.
            new Thread(conn::disconnect, "push-drop").start();
        }
    }

    /** Back on a network: try now rather than at the end of a long backoff. */
    private void watchNetwork() {
        ConnectivityManager cm = getSystemService(ConnectivityManager.class);
        if (cm == null) return;
        networkCallback = new ConnectivityManager.NetworkCallback() {
            @Override
            public void onAvailable(Network network) {
                wake();
                retryTimerCallbacks();
            }

            @Override
            public void onLost(Network network) {
                LocalTimerStore.clearServerReachable(PushService.this);
                wake();
            }
        };
        try {
            cm.registerDefaultNetworkCallback(networkCallback);
        } catch (Exception e) {
            Log.w(TAG, "no network callback: " + e.getMessage());
            networkCallback = null;
        }
    }

    private void shutDown() {
        running = false;
        LocalTimerStore.clearServerReachable(this);
        dropConnection();
        wake();
        if (worker != null) worker.interrupt();
    }

    private void startForegroundCompat() {
        Notification notification = BackgroundNotice.build(
                this, PushNotifier.STATUS_ICON, "Connected for notifications",
                PushNotifier.openIntent(this, "/settings", SERVICE_NOTIFICATION_ID));
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
                startForeground(SERVICE_NOTIFICATION_ID, notification,
                        ServiceInfo.FOREGROUND_SERVICE_TYPE_REMOTE_MESSAGING);
            } else {
                startForeground(SERVICE_NOTIFICATION_ID, notification);
            }
        } catch (Exception e) {
            Log.w(TAG, "startForeground refused: " + e.getMessage());
        }
    }

    @Override
    public void onDestroy() {
        shutDown();
        LocalTimerStore.clearServerReachable(this);
        if (updates != null) updates.shutdownNow();
        if (timerSync != null) timerSync.shutdownNow();
        if (networkCallback != null) {
            ConnectivityManager cm = getSystemService(ConnectivityManager.class);
            try {
                if (cm != null) cm.unregisterNetworkCallback(networkCallback);
            } catch (Exception ignored) {
                // Already gone.
            }
        }
        super.onDestroy();
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }
}
