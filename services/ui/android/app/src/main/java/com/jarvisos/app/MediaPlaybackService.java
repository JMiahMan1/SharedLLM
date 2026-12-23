package com.jarvisos.app;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.media.MediaMetadata;
import android.media.session.MediaSession;
import android.media.session.PlaybackState;
import android.net.wifi.WifiManager;
import android.os.Build;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.os.PowerManager;
import android.util.Log;

import java.io.UnsupportedEncodingException;
import java.net.URLEncoder;

/**
 * Keeps the app's own music playing once it is not on screen.
 *
 * The web player streams inside the WebView. Android freezes a backgrounded
 * app that has no foreground service within seconds, which is what stopped
 * playback whenever the app was switched away from or the screen went off. A
 * media-playback foreground service while something is playing prevents that,
 * and its MediaStyle notification (with a MediaSession) gives the lock screen,
 * headset buttons and Bluetooth play/pause/skip, all routed back to the web
 * player through {@link JarvisMediaPlugin}.
 *
 * When the app is swiped away mid-song the WebView, and the web player with
 * it, is gone. If something was playing, this service then becomes the player
 * itself ({@link NativeSendspinPlayer}, same Sendspin player id) so the music
 * carries on; opening the app hands it back ({@link #reclaim}).
 */
public class MediaPlaybackService extends Service {
    private static final String TAG = "MediaPlayback";
    private static final String CHANNEL_ID = "media_playback";
    private static final int NOTIFICATION_ID = 0x10D1;

    interface ActionListener {
        void onAction(String action);
    }

    static volatile ActionListener listener;

    /** What the web player last reported, so a hand-off knows who to be. */
    private static volatile boolean lastPlaying;
    private static volatile String lastPlayerId;
    private static volatile String lastPlayerName;
    private static volatile int lastVolume = 70;
    private static volatile NativeSendspinPlayer nativePlayer;
    private static volatile MediaPlaybackService instance;

    /** Last desired duck state, applied to every (re)created native player, including
     *  after a kiosk reconnect (M-2). */
    private static volatile boolean desiredDucked = false;
    /** Last desired duck gain, applied to every (re)created native player (M-2). */
    private static volatile float desiredDuckGain = 0.25f;
    /** When kiosk mode is on, the native Sendspin player reconnects continuously. */
    private static volatile boolean kioskMode;
    /** Exponential backoff counter for kiosk reconnects. */
    private static volatile int reconnectAttempts;

    private final Handler main = new Handler(Looper.getMainLooper());
    private PowerManager.WakeLock wakeLock;
    private WifiManager.WifiLock wifiLock;

    private MediaSession session;
    private String title = "Jarvis";
    private String artist = "";
    private boolean playing = false;

    static void update(Context context, String title, String artist, boolean playing,
                       String playerId, String playerName, int volume) {
        update(context, title, artist, playing, playerId, playerName, volume, false);
    }

    /**
     * {@code speech} marks the app's own read-aloud (a Bible study section)
     * rather than music. It keeps the same notification and foreground service
     * so reading carries on with the screen off, but it is never handed off to
     * the native music player when the app goes away: there is nothing for
     * that player to carry on, and it would start the last music instead.
     */
    static void update(Context context, String title, String artist, boolean playing,
                       String playerId, String playerName, int volume, boolean speech) {
        lastPlaying = playing && !speech;
        if (playerId != null && !playerId.isEmpty()) lastPlayerId = playerId;
        if (playerName != null && !playerName.isEmpty()) lastPlayerName = playerName;
        lastVolume = volume;
        Intent intent = new Intent(context, MediaPlaybackService.class)
                .setAction("update")
                .putExtra("title", title)
                .putExtra("artist", artist)
                .putExtra("playing", playing);
        try {
            if (playing && Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                context.startForegroundService(intent);
            } else {
                context.startService(intent);
            }
        } catch (Exception e) {
            Log.w(TAG, "could not update: " + e.getMessage());
        }
    }

    /**
     * The app's screen is going away. If the web player was playing, keep the
     * music going natively; otherwise there is nothing to keep, so stop.
     */
    static void handOff(Context context) {
        if (!lastPlaying || lastPlayerId == null || nativePlayer != null) {
            if (nativePlayer == null) stop(context);
            return;
        }
        MediaPlaybackService s = instance;
        if (s != null) {
            // The service is already running (foreground while playing). Dispatch
            // directly so the hand-off does not depend on a background
            // startForegroundService()/startService() call, which Android 8+/12+
            // can block when the app is being swiped away. This is the same
            // in-process path onTaskRemoved uses as its backstop.
            s.main.post(() -> {
                // The service may have been destroyed between the check above
                // and this runnable: starting a player on a dead service would
                // hold the wake/Wi-Fi locks with nothing to release them.
                if (instance != s) return;
                if (nativePlayer == null && lastPlaying && lastPlayerId != null) {
                    // The start intent carries no kioskMode, which clears it; do the same here.
                    kioskMode = false;
                    s.startNativeHandOff();
                }
            });
            return;
        }
        Intent intent = new Intent(context, MediaPlaybackService.class)
                .setAction("native")
                .putExtra("playerId", lastPlayerId)
                .putExtra("playerName", lastPlayerName)
                .putExtra("volume", lastVolume);
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                context.startForegroundService(intent);
            } else {
                context.startService(intent);
            }
        } catch (Exception e) {
            Log.w(TAG, "could not hand off: " + e.getMessage());
        }
    }

    /**
     * The app is back: end the native player so the web player can be the
     * phone's player again. Returns whether music was playing, so the web
     * player can carry on from where the native one stopped.
     */
    static boolean reclaim() {
        NativeSendspinPlayer p = nativePlayer;
        if (p == null) return false;
        boolean wasPlaying = p.isPlaying();
        nativePlayer = null;
        p.close();
        MediaPlaybackService s = instance;
        if (s != null) s.main.post(s::releaseLocks);
        return wasPlaying;
    }

    /** Duck/unduck the active native player (kiosk hardware arbitration + alarm).
     *  Persists the desired state so it is reapplied to any (re)created player (M-2). */
    static void setDucked(boolean active, float gain) {
        desiredDucked = active;
        desiredDuckGain = gain;
        NativeSendspinPlayer p = nativePlayer;
        if (p != null) p.setDucked(active, gain);
    }

    static void stop(Context context) {
        // stopService is always allowed. startService with a "stop" action is
        // refused from the background (Android 8+), which is where a paused
        // player is, so the paused notification used to stay behind.
        try {
            context.stopService(new Intent(context, MediaPlaybackService.class));
        } catch (Exception e) {
            Log.w(TAG, "could not stop: " + e.getMessage());
        }
    }

    @Override
    public void onCreate() {
        super.onCreate();
        instance = this;
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            NotificationManager nm = getSystemService(NotificationManager.class);
            if (nm != null && nm.getNotificationChannel(CHANNEL_ID) == null) {
                NotificationChannel ch = new NotificationChannel(
                        CHANNEL_ID, "Now playing", NotificationManager.IMPORTANCE_LOW);
                ch.setDescription("Playback controls while music or an audiobook plays.");
                ch.setShowBadge(false);
                nm.createNotificationChannel(ch);
            }
        }
        session = new MediaSession(this, "JarvisMedia");
        session.setCallback(new MediaSession.Callback() {
            @Override public void onPlay() { dispatch("play"); }
            @Override public void onPause() { dispatch("pause"); }
            @Override public void onSkipToNext() { dispatch("next"); }
            @Override public void onSkipToPrevious() { dispatch("previous"); }
            @Override public void onStop() { dispatch("pause"); }
        });
        session.setActive(true);
    }

    private void dispatch(String action) {
        NativeSendspinPlayer p = nativePlayer;
        if (p != null) {
            p.command(action);
            return;
        }
        ActionListener l = listener;
        if (l != null) {
            l.onAction(action);
        } else {
            Log.w(TAG, "no web player listening for " + action);
        }
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        String action = intent != null ? intent.getAction() : null;
        if ("stop".equals(action)) {
            stopForeground(true);
            stopSelf();
            return START_NOT_STICKY;
        }
        if ("play".equals(action) || "pause".equals(action) || "next".equals(action) || "previous".equals(action)) {
            dispatch(action);
            return START_NOT_STICKY;
        }
        if ("native".equals(action)) {
            // The intent carries who to be, in case this is a fresh process.
            String id = intent.getStringExtra("playerId");
            if (id != null && !id.isEmpty()) lastPlayerId = id;
            String name = intent.getStringExtra("playerName");
            if (name != null && !name.isEmpty()) lastPlayerName = name;
            lastVolume = intent.getIntExtra("volume", lastVolume);
            kioskMode = intent.getBooleanExtra("kioskMode", false);
            startNativeHandOff();
            return START_NOT_STICKY;
        }
        if (intent != null && "update".equals(action)) {
            title = valueOr(intent.getStringExtra("title"), "Jarvis");
            artist = valueOr(intent.getStringExtra("artist"), "");
            playing = intent.getBooleanExtra("playing", false);
        }
        publish();
        // Not sticky: after the process dies there is no web player to resume.
        return START_NOT_STICKY;
    }

    /**
     * Start the native player as the hand-off target: the same initialization
     * the {"native"} start intent performs, whether the hand-off arrives as an
     * intent (fresh process) or in-process through {@link #handOff} while the
     * service is already running. Resets the kiosk reconnect state so a
     * hand-off after kiosk mode cannot inherit stale backoff reconnects.
     */
    private void startNativeHandOff() {
        reconnectAttempts = 0;
        startNative();
        publish();
    }

    /** Become the phone's Music Assistant player, as the web player was. */
    private void startNative() {
        if (nativePlayer != null || lastPlayerId == null) return;
        String url = sendspinUrl();
        if (url == null) {
            Log.w(TAG, "no server or API key saved; cannot keep playing");
            return;
        }
        String name = lastPlayerName != null ? lastPlayerName : "Jarvis Web Player (Mobile)";
        nativePlayer = new NativeSendspinPlayer(url, lastPlayerId, name, lastVolume, true, new NativeSendspinPlayer.Listener() {
            @Override
            public void onMetadata(String t, String a) {
                main.post(() -> {
                    title = valueOr(t, title);
                    artist = a == null ? "" : a;
                    publish();
                });
            }

            @Override
            public void onPlaying(boolean isPlaying) {
                main.post(() -> {
                    playing = isPlaying;
                    publish();
                });
            }

            @Override
            public void onClosed(String reason) {
                main.post(() -> {
                    if (nativePlayer != null) {
                        nativePlayer = null;
                        playing = false;
                        publish();
                    }
                    releaseLocks();
                    // Kiosk mode: keep Music Assistant Sendspin connected
                    // continuously with exponential backoff reconnects.
                    if (kioskMode) scheduleReconnect();
                });
            }
        });
        // Apply the persisted duck state immediately, including after a kiosk
        // reconnect (M-2).
        nativePlayer.setDucked(desiredDucked, desiredDuckGain);
        acquireLocks();
        playing = true;
        // Give the WebView's own socket a moment to close, so Music Assistant
        // does not see this player id twice.
        NativeSendspinPlayer p = nativePlayer;
        main.postDelayed(() -> {
            if (nativePlayer == p) p.connect();
        }, 1_000);
    }

    /** wss://<server>/api/sendspin?token=<api key>, the socket the web player uses. */
    private String sendspinUrl() {
        android.content.SharedPreferences prefs = TokenBridgePlugin.prefs(this);
        String server = prefs.getString(TokenBridgePlugin.KEY_SERVER_URL, null);
        String key = prefs.getString(TokenBridgePlugin.KEY_API_KEY, null);
        if (server == null || server.isEmpty() || key == null || key.isEmpty()) return null;
        String base = server.replaceAll("/+$", "");
        if (base.startsWith("https://")) base = "wss://" + base.substring(8);
        else if (base.startsWith("http://")) base = "ws://" + base.substring(7);
        try {
            return base + "/api/sendspin?token=" + URLEncoder.encode(key, "UTF-8");
        } catch (UnsupportedEncodingException e) {
            return null; // UTF-8 is always there
        }
    }

    private void acquireLocks() {
        try {
            PowerManager pm = (PowerManager) getSystemService(Context.POWER_SERVICE);
            if (pm != null && wakeLock == null) {
                wakeLock = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "jarvis:native-player");
                wakeLock.setReferenceCounted(false);
                wakeLock.acquire(6 * 60 * 60 * 1000L);
            }
            WifiManager wm = (WifiManager) getApplicationContext().getSystemService(Context.WIFI_SERVICE);
            if (wm != null && wifiLock == null) {
                wifiLock = wm.createWifiLock(WifiManager.WIFI_MODE_FULL_HIGH_PERF, "jarvis:native-player");
                wifiLock.setReferenceCounted(false);
                wifiLock.acquire();
            }
        } catch (Exception e) {
            Log.w(TAG, "could not hold the device awake: " + e.getMessage());
        }
    }

    private void releaseLocks() {
        if (wakeLock != null && wakeLock.isHeld()) wakeLock.release();
        if (wifiLock != null && wifiLock.isHeld()) wifiLock.release();
        wakeLock = null;
        wifiLock = null;
    }

    /** Reconnect the native player after an exponential backoff (kiosk mode only). */
    private void scheduleReconnect() {
        int delayMs = Math.min(1000 * (1 << Math.min(reconnectAttempts, 10)), 30_000);
        reconnectAttempts++;
        main.postDelayed(() -> {
            if (kioskMode && nativePlayer == null) startNative();
        }, delayMs);
    }

    @Override
    public void onTaskRemoved(Intent rootIntent) {
        // The app was swiped away; the plugin's onDestroy usually handed off
        // already, but Android does not promise that callback.
        if (lastPlaying && nativePlayer == null) {
            startNativeHandOff();
        }
        super.onTaskRemoved(rootIntent);
    }

    private static String valueOr(String s, String fallback) {
        return s == null || s.isEmpty() ? fallback : s;
    }

    private void publish() {
        session.setMetadata(new MediaMetadata.Builder()
                .putString(MediaMetadata.METADATA_KEY_TITLE, title)
                .putString(MediaMetadata.METADATA_KEY_ARTIST, artist)
                .build());
        session.setPlaybackState(new PlaybackState.Builder()
                .setActions(PlaybackState.ACTION_PLAY | PlaybackState.ACTION_PAUSE | PlaybackState.ACTION_PLAY_PAUSE
                        | PlaybackState.ACTION_SKIP_TO_NEXT | PlaybackState.ACTION_SKIP_TO_PREVIOUS)
                .setState(playing ? PlaybackState.STATE_PLAYING : PlaybackState.STATE_PAUSED,
                        PlaybackState.PLAYBACK_POSITION_UNKNOWN, 1f)
                .build());

        Notification.Builder b = Build.VERSION.SDK_INT >= Build.VERSION_CODES.O
                ? new Notification.Builder(this, CHANNEL_ID)
                : new Notification.Builder(this);
        b.setSmallIcon(android.R.drawable.ic_media_play)
                .setContentTitle(title)
                .setContentText(artist)
                .setOngoing(playing)
                .setShowWhen(false)
                .setVisibility(Notification.VISIBILITY_PUBLIC)
                .setContentIntent(openApp())
                .setDeleteIntent(command("stop", 4))
                .addAction(new Notification.Action.Builder(
                        android.R.drawable.ic_media_previous, "Previous", command("previous", 1)).build())
                .addAction(playing
                        ? new Notification.Action.Builder(android.R.drawable.ic_media_pause, "Pause", command("pause", 2)).build()
                        : new Notification.Action.Builder(android.R.drawable.ic_media_play, "Play", command("play", 2)).build())
                .addAction(new Notification.Action.Builder(
                        android.R.drawable.ic_media_next, "Next", command("next", 3)).build())
                .setStyle(new Notification.MediaStyle()
                        .setMediaSession(session.getSessionToken())
                        .setShowActionsInCompactView(0, 1, 2));
        Notification notification = b.build();
        try {
            if (playing) {
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                    startForeground(NOTIFICATION_ID, notification, ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK);
                } else {
                    startForeground(NOTIFICATION_ID, notification);
                }
            } else {
                // Paused: let Android reclaim us, but keep the controls up so
                // playback can be resumed from the shade or lock screen.
                stopForeground(false);
                NotificationManager nm = getSystemService(NotificationManager.class);
                if (nm != null) nm.notify(NOTIFICATION_ID, notification);
            }
        } catch (Exception e) {
            Log.w(TAG, "foreground refused: " + e.getMessage());
        }
    }

    private PendingIntent command(String action, int requestCode) {
        Intent intent = new Intent(this, MediaPlaybackService.class).setAction(action);
        int flags = PendingIntent.FLAG_UPDATE_CURRENT
                | (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M ? PendingIntent.FLAG_IMMUTABLE : 0);
        return PendingIntent.getService(this, requestCode, intent, flags);
    }

    private PendingIntent openApp() {
        return PushNotifier.openIntent(this, "/media", 0x10D2);
    }

    @Override
    public void onDestroy() {
        NativeSendspinPlayer p = nativePlayer;
        nativePlayer = null;
        if (p != null) p.close();
        releaseLocks();
        instance = null;
        if (session != null) {
            session.setActive(false);
            session.release();
        }
        stopForeground(true);
        NotificationManager nm = getSystemService(NotificationManager.class);
        if (nm != null) nm.cancel(NOTIFICATION_ID);
        super.onDestroy();
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }
}
