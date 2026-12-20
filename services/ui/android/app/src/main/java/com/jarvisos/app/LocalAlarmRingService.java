package com.jarvisos.app;

import android.app.Notification;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.media.AudioAttributes;
import android.media.AudioManager;
import android.media.MediaPlayer;
import android.media.RingtoneManager;
import android.net.Uri;
import android.os.Build;
import android.os.IBinder;
import android.os.PowerManager;
import android.os.VibrationEffect;
import android.os.Vibrator;
import android.util.Log;
import androidx.core.app.NotificationCompat;

/**
 * Rings a timer or alarm the device scheduled itself, until somebody stops
 * it: the offline half of the local timer schedule (docs/PUSH.md). When the
 * hub cannot announce a firing, this is the household's voice - the alarm
 * stream, looping, with vibration and the screen lit - and the ongoing
 * notification carries the same three answers the server's firing notice
 * offers: Stop, Snooze 5 min, +1 min.
 *
 * <p>Each answer updates the local record and queues the matching push
 * callback ({@code timer_stop}, {@code timer_snooze}, {@code timer_add_minute}
 * - the registry's own handlers) for the next time the server is reachable,
 * so the server's schedule converges with what the device did while offline.
 *
 * <p>The ring has no timeout: an alarm somebody set to be woken by must not
 * silence itself. The wake locks are capped (ten minutes of screen, five of
 * CPU) so a forgotten ring cannot drain the battery or hold the device
 * awake forever; the audio loops on until an answer or the process dies.
 */
public class LocalAlarmRingService extends Service {
    private static final String TAG = "LocalAlarmRingService";
    static final String ACTION_STOP = "stop";
    static final String ACTION_SNOOZE = "snooze";
    static final String ACTION_PLUS_ONE = "plus1";
    static final String EXTRA_TIMER_ID = "timer_id";
    private static final int NOTIFICATION_ID = 0x10E2;
    /** Screen-on cap for a ring nobody answers; the audio itself is uncapped. */
    private static final long SCREEN_WAKE_MS = 10 * 60_000L;
    private static final long CPU_WAKE_MS = 5 * 60_000L;
    /** Repeating buzz: wait, buzz, pause, buzz, then a longer pause, repeat. */
    private static final long[] VIBE_PATTERN = {0, 600, 400, 600};

    private MediaPlayer player;
    private Vibrator vibrator;
    private PowerManager.WakeLock cpuWake;
    private PowerManager.WakeLock screenWake;
    private AudioManager audio;
    private int previousAlarmVolume = -1;
    private String timerId;
    /** True only while this process has a ring service actually running. */
    private static volatile boolean running = false;
    /** The timer id this service is ringing now, or "" when idle. */
    private static volatile String runningTimerId = "";

    static boolean isRunning() {
        return running;
    }

    static String runningTimerId() {
        return runningTimerId;
    }

    /**
     * Start ringing {@code timerId}. Returns false when the service could not
     * be started (background-start restrictions); the caller then falls back.
     */
    static boolean start(Context context, String timerId) {
        Intent intent = new Intent(context, LocalAlarmRingService.class)
                .putExtra(EXTRA_TIMER_ID, timerId);
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                context.startForegroundService(intent);
            } else {
                context.startService(intent);
            }
            return true;
        } catch (Exception e) {
            Log.w(TAG, "could not start: " + e.getMessage());
            return false;
        }
    }

    /**
     * Stop the ring for {@code timerId}. When {@code timerId} is empty/null this is a
     * global stop (used by the UI/native bridge). A non-empty id only stops when it
     * matches the currently ringing timer (or the persisted ringing marker for that
     * timer), so stopping one alarm never silences a different one.
     */
    /**
     * Silence a local ring when the server has already decided the timer's fate
     * (sync/cancel/delete/pause/fired). Does not mutate the local timer record or
     * queue callbacks.
     */
    static void silenceForServerUpdate(Context context, String timerId) {
        Context app = context.getApplicationContext();
        if (timerId == null || timerId.isEmpty()) return;
        String current = runningTimerId;
        String storeRinging = "";
        try {
            storeRinging = LocalTimerStore.ringing(app);
        } catch (Exception ignored) {
        }
        boolean matchesRunning = running && timerId.equals(current);
        boolean matchesStore = timerId.equals(storeRinging);
        if (!matchesRunning && !matchesStore) return;
        try {
            LocalTimerStore.setRinging(app, "");
        } catch (Exception ignored) {
        }
        try {
            app.stopService(new Intent(app, LocalAlarmRingService.class));
        } catch (Exception ignored) {
        }
    }

    static void stop(Context context, String timerId) {
        Context app = context.getApplicationContext();
        boolean global = timerId == null || timerId.isEmpty();
        String current = runningTimerId;
        String storeRinging = "";
        try {
            storeRinging = LocalTimerStore.ringing(app);
        } catch (Exception ignored) {
            // Best effort: still stop the service when it is the running one.
        }
        boolean matchesRunning = running && current != null && !current.isEmpty()
                && (global || current.equals(timerId));
        boolean matchesStore = storeRinging != null && !storeRinging.isEmpty()
                && (global || storeRinging.equals(timerId));
        if (!global && !matchesRunning && !matchesStore) {
            return;
        }

        String ringingNow = "";
        try {
            ringingNow = LocalTimerStore.ringing(app);
        } catch (Exception ignored) {
        }
        // If stopping the timer that is actually ringing, update local store so the
        // timer does not re-ring and callbacks remain consistent.
        if (ringingNow != null && !ringingNow.isEmpty() && (global || ringingNow.equals(timerId))) {
            try {
                LocalTimerStore.localStop(app, ringingNow);
            } catch (Exception ignored) {
            }
            try {
                LocalTimerStore.setRinging(app, "");
            } catch (Exception ignored) {
            }
            try {
                LocalTimerAlarms.reschedule(app);
            } catch (Exception ignored) {
            }
        } else if (matchesStore) {
            try {
                LocalTimerStore.setRinging(app, "");
            } catch (Exception ignored) {
            }
        }

        try {
            app.stopService(new Intent(app, LocalAlarmRingService.class));
        } catch (Exception e) {
            Log.w(TAG, "could not stop: " + e.getMessage());
        }
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        String action = intent != null ? intent.getAction() : null;
        String id = intent != null ? intent.getStringExtra(EXTRA_TIMER_ID) : null;
        if (action != null && id != null) {
            if (ACTION_STOP.equals(action)) {
                answer(id, true, 0, null);
                return START_NOT_STICKY;
            }
            if (ACTION_SNOOZE.equals(action)) {
                answer(id, false, 5, "timer_snooze");
                return START_NOT_STICKY;
            }
            if (ACTION_PLUS_ONE.equals(action)) {
                answer(id, false, 1, "timer_add_minute");
                return START_NOT_STICKY;
            }
        }
        timerId = intent != null ? intent.getStringExtra(EXTRA_TIMER_ID) : null;
        if (timerId == null || timerId.isEmpty()) {
            running = false;
            runningTimerId = "";
            try {
                LocalTimerStore.setRinging(this, "");
            } catch (Exception ignored) {
            }
            stopSelf();
            return START_NOT_STICKY;
        }
        if (!startForegroundCompat()) {
            // The foreground notification was refused (background start limits,
            // notifications off, ...): stop right away so Android does not kill
            // the app for a foreground service that never started, clear the
            // persisted ring, and use the in-app ringer as the fallback.
            Log.w(TAG, "foreground service refused for timer " + timerId + "; falling back");
            running = false;
            runningTimerId = "";
            try {
                LocalTimerStore.setRinging(this, "");
            } catch (Exception ignored) {
            }
            fallbackRing(timerId);
            stopSelf();
            return START_NOT_STICKY;
        }
        startRinging();
        running = true;
        runningTimerId = timerId;
        // Redeliver the ring intent if the process dies mid-ring: an alarm
        // somebody set must not silence itself because the system reclaimed
        // the service. The answer actions above are START_NOT_STICKY, so a
        // stopped ring is never redelivered.
        return START_REDELIVER_INTENT;
    }

    private void fallbackRing(String id) {
        LocalTimerRules.Record r = LocalTimerRules.parse(LocalTimerStore.get(this, id));
        String title = r != null && !r.title.isEmpty() ? r.title : "Alarm";
        try {
            FindPhoneService.startAlarm(this, title, r != null && !r.title.isEmpty() ? r.title : "");
        } catch (Exception e) {
            Log.w(TAG, "fallback ringer could not start: " + e.getMessage());
        }
    }

    /**
     * An answer from the notification: update the local record, queue the
     * server callback, re-arm what is left, and stop ringing. The queue is
     * flushed off the main thread (the send blocks on the network).
     */
    private void answer(String id, boolean stop, long minutes, String callback) {
        Context app = getApplicationContext();
        // Only act on the timer this service is (or was) ringing. A stale action for
        // a different timer must not stop or mutate this ring.
        String current = timerId;
        if (current == null || current.isEmpty() || !current.equals(id)) {
            return;
        }
        try {
            if (stop) {
                LocalTimerStore.localStop(app, id);
            } else {
                LocalTimerStore.snooze(app, id, minutes, callback);
            }
            // Re-arms the rest and flushes the queued callback off the main thread.
            LocalTimerAlarms.reschedule(app);
        } finally {
            running = false;
            runningTimerId = "";
            try {
                LocalTimerStore.setRinging(app, "");
            } catch (Exception ignored) {
            }
            stopRinging();
            try {
                stopForeground(true);
            } catch (Exception ignored) {
            }
            stopSelf();
        }
    }

    private void startRinging() {
        stopRinging();
        PowerManager pm = getSystemService(PowerManager.class);
        if (pm != null) {
            cpuWake = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "jarvis:local-timer");
            cpuWake.setReferenceCounted(false);
            cpuWake.acquire(CPU_WAKE_MS);
            screenWake = screenWakeLock(pm);
            if (screenWake != null) screenWake.acquire(SCREEN_WAKE_MS);
        }
        if (audio == null) audio = getSystemService(AudioManager.class);
        if (audio != null) {
            try {
                previousAlarmVolume = audio.getStreamVolume(AudioManager.STREAM_ALARM);
                audio.setStreamVolume(AudioManager.STREAM_ALARM,
                        audio.getStreamMaxVolume(AudioManager.STREAM_ALARM), 0);
            } catch (Exception e) {
                previousAlarmVolume = -1;
                Log.w(TAG, "could not raise the alarm volume: " + e.getMessage());
            }
        }
        Uri uri = RingtoneManager.getDefaultUri(RingtoneManager.TYPE_ALARM);
        if (uri == null) uri = RingtoneManager.getDefaultUri(RingtoneManager.TYPE_RINGTONE);
        if (uri == null) uri = RingtoneManager.getDefaultUri(RingtoneManager.TYPE_NOTIFICATION);
        if (uri != null) {
            try {
                MediaPlayer p = new MediaPlayer();
                p.setAudioAttributes(new AudioAttributes.Builder()
                        .setUsage(AudioAttributes.USAGE_ALARM)
                        .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION)
                        .build());
                p.setDataSource(this, uri);
                p.setLooping(true);
                p.prepare();
                p.start();
                player = p;
            } catch (Exception e) {
                Log.w(TAG, "no alarm sound: " + e.getMessage());
            }
        }
        if (vibrator == null) {
            vibrator = getSystemService(Vibrator.class);
        }
        if (vibrator != null && vibrator.hasVibrator() && Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            // Repeat index 0: buzz until cancelled - an alarm must not settle.
            vibrator.vibrate(VibrationEffect.createWaveform(VIBE_PATTERN, 0));
        }
    }

    @SuppressWarnings("deprecation")
    private PowerManager.WakeLock screenWakeLock(PowerManager pm) {
        // The modern ways to light the screen (a full-screen intent) need an
        // activity this service must not steal from the kiosk lock screens;
        // the capped bright wake lock is the permitted fallback.
        try {
            PowerManager.WakeLock lock = pm.newWakeLock(
                    PowerManager.SCREEN_BRIGHT_WAKE_LOCK | PowerManager.ACQUIRE_CAUSES_WAKEUP,
                    "jarvis:local-timer-screen");
            lock.setReferenceCounted(false);
            return lock;
        } catch (Exception e) {
            return null;
        }
    }

    private void stopRinging() {
        if (player != null) {
            try {
                if (player.isPlaying()) player.stop();
            } catch (Exception ignored) {
                // Already stopped.
            }
            player.release();
            player = null;
        }
        if (vibrator != null) {
            vibrator.cancel();
            vibrator = null;
        }
        release(cpuWake);
        cpuWake = null;
        release(screenWake);
        screenWake = null;
        if (audio != null && previousAlarmVolume >= 0) {
            try {
                audio.setStreamVolume(AudioManager.STREAM_ALARM, previousAlarmVolume, 0);
            } catch (Exception ignored) {
                // Volume changed under us; nothing to restore.
            }
        }
        previousAlarmVolume = -1;
    }

    private static void release(PowerManager.WakeLock lock) {
        if (lock != null) {
            try {
                if (lock.isHeld()) lock.release();
            } catch (Exception ignored) {
            }
        }
    }

    private boolean startForegroundCompat() {
        PushNotifier.ensureChannels(this);
        Notification notification = buildNotification();
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                startForeground(NOTIFICATION_ID, notification,
                        ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK);
            } else {
                startForeground(NOTIFICATION_ID, notification);
            }
            return true;
        } catch (Exception e) {
            Log.w(TAG, "foreground refused: " + e.getMessage());
            return false;
        }
    }

    private Notification buildNotification() {
        LocalTimerRules.Record r = LocalTimerRules.parse(LocalTimerStore.get(this,
                timerId == null ? "" : timerId));
        String emoji = r != null && r.emoji != null ? r.emoji + " " : "";
        String title = r != null && !r.title.isEmpty() ? emoji + r.title : emoji + "Alarm";
        String body = r != null && r.isAlarm()
                ? "Alarm - rings until you answer it."
                : "Timer done - rings until you answer it.";
        return new NotificationCompat.Builder(this, PushCategories.channelId("timers", 5))
                .setSmallIcon(PushCategories.icon("timers", 5))
                .setContentTitle(title)
                .setContentText(body)
                .setStyle(new NotificationCompat.BigTextStyle().bigText(body))
                .setPriority(NotificationCompat.PRIORITY_MAX)
                .setCategory(NotificationCompat.CATEGORY_ALARM)
                .setVisibility(NotificationCompat.VISIBILITY_PUBLIC)
                .setOngoing(true)
                .setAutoCancel(false)
                .setSilent(true)
                .setContentIntent(PushNotifier.openIntent(this, "/communication", NOTIFICATION_ID))
                .addAction(answerAction("Stop", ACTION_STOP))
                .addAction(answerAction("Snooze 5 min", ACTION_SNOOZE))
                .addAction(answerAction("+1 min", ACTION_PLUS_ONE))
                .build();
    }

    private NotificationCompat.Action answerAction(String label, String action) {
        Intent i = new Intent(this, LocalAlarmRingService.class)
                .setAction(action)
                .putExtra(EXTRA_TIMER_ID, timerId == null ? "" : timerId);
        int flags = PendingIntent.FLAG_UPDATE_CURRENT
                | (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M ? PendingIntent.FLAG_IMMUTABLE : 0);
        return new NotificationCompat.Action.Builder(0, label,
                PendingIntent.getService(this, action.hashCode(), i, flags)).build();
    }

    @Override
    public void onDestroy() {
        String current = timerId;
        running = false;
        runningTimerId = "";
        stopRinging();
        try {
            String storeRinging = LocalTimerStore.ringing(this);
            if (storeRinging == null || storeRinging.isEmpty()
                    || (current != null && current.equals(storeRinging))) {
                LocalTimerStore.setRinging(this, "");
            }
        } catch (Exception ignored) {
        }
        try {
            stopForeground(true);
        } catch (Exception ignored) {
        }
        super.onDestroy();
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }
}