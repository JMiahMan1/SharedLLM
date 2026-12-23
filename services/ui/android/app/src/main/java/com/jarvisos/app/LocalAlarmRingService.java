package com.jarvisos.app;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.media.AudioAttributes;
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
 * Sounds the ring at the head of {@link AlarmRings}: the alarm stream, looping, with
 * vibration, at the person's own alarm volume, until somebody answers it on any device.
 * Its notification opens {@link AlarmRingActivity} over the lock screen and carries the
 * same Stop, Snooze and +1 min, so a ring can always be ended without unlocking.
 *
 * <p>The service keeps nothing of its own: started again after its process died, it reads
 * the list and goes on, or stops when there is nothing left to ring. When Android will
 * not let it start, a notification with its own repeating sound rings instead.
 */
public class LocalAlarmRingService extends Service {
    private static final String TAG = "LocalAlarmRingService";
    static final int NOTIFICATION_ID = 0x10E2;
    /** Makes no sound itself, because this service does; high, or no page opens on the lock screen. */
    static final String CHANNEL = "alarm_ring";
    private static final long SCREEN_WAKE_MS = 10 * 60_000L;
    /** Repeating buzz: wait, buzz, pause, buzz, then a longer pause, repeat. */
    private static final long[] VIBE_PATTERN = {0, 600, 400, 600, 900};
    private static final AudioAttributes ALARM_AUDIO = new AudioAttributes.Builder()
            .setUsage(AudioAttributes.USAGE_ALARM)
            .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION)
            .build();

    /** The running service; main thread only, apart from {@link #isRunning}. */
    private static volatile LocalAlarmRingService instance;

    private MediaPlayer player;
    private Vibrator vibrator;
    private PowerManager.WakeLock screenWake;
    private String soundingKey = "";

    static boolean isRunning() {
        return instance != null;
    }

    /** Match {@link AlarmRings}: start, change to the next ring, or stop. Main thread only. */
    static void update(Context app) {
        if (instance != null) {
            instance.sound();
            return;
        }
        AlarmRings.Ring ring = AlarmRings.current(app);
        if (ring == null) {
            NotificationManager nm = app.getSystemService(NotificationManager.class);
            if (nm != null) nm.cancel(NOTIFICATION_ID);
            return;
        }
        try {
            Intent intent = new Intent(app, LocalAlarmRingService.class);
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                app.startForegroundService(intent);
            } else {
                app.startService(intent);
            }
        } catch (Exception e) {
            Log.w(TAG, "could not start; ringing through a notification: " + e.getMessage());
            ringThroughNotification(app, ring);
        }
    }

    @Override
    public void onCreate() {
        super.onCreate();
        instance = this;
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        AlarmRings.Ring ring = AlarmRings.current(this);
        try {
            // Android requires this even when the ring was answered while the service was starting.
            Notification n = notification(this, ring, CHANNEL).build();
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                startForeground(NOTIFICATION_ID, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK);
            } else {
                startForeground(NOTIFICATION_ID, n);
            }
        } catch (Exception e) {
            Log.w(TAG, "foreground refused; ringing through a notification: " + e.getMessage());
            if (ring != null) ringThroughNotification(this, ring);
            stopSelf();
            return START_NOT_STICKY;
        }
        sound();
        return START_STICKY;
    }

    private void sound() {
        AlarmRings.Ring ring = AlarmRings.current(this);
        if (ring == null) {
            silence();
            stopForeground(true);
            stopSelf();
            return;
        }
        if (ring.key.equals(soundingKey)) return;
        boolean next = !soundingKey.isEmpty();
        silence();
        soundingKey = ring.key;
        if (next) {
            NotificationManager nm = getSystemService(NotificationManager.class);
            if (nm != null) nm.notify(NOTIFICATION_ID, notification(this, ring, CHANNEL).build());
        }
        lightScreen();
        playSound();
        vibrate();
    }

    private void playSound() {
        for (int type : new int[] {RingtoneManager.TYPE_ALARM, RingtoneManager.TYPE_RINGTONE,
                RingtoneManager.TYPE_NOTIFICATION}) {
            Uri uri = RingtoneManager.getDefaultUri(type);
            if (uri == null) continue;
            MediaPlayer p = new MediaPlayer();
            try {
                p.setAudioAttributes(ALARM_AUDIO);
                p.setWakeMode(this, PowerManager.PARTIAL_WAKE_LOCK);
                p.setDataSource(this, uri);
                p.setLooping(true);
                p.prepare();
                p.start();
                player = p;
                return;
            } catch (Exception e) {
                p.release();
                Log.w(TAG, "sound " + type + " did not play: " + e.getMessage());
            }
        }
    }

    private void vibrate() {
        vibrator = getSystemService(Vibrator.class);
        if (vibrator == null || !vibrator.hasVibrator() || Build.VERSION.SDK_INT < Build.VERSION_CODES.O) return;
        // As an alarm: Android ignores any other vibration from an app that is not on screen.
        vibrator.vibrate(VibrationEffect.createWaveform(VIBE_PATTERN, 0), ALARM_AUDIO);
    }

    @SuppressWarnings("deprecation")
    private void lightScreen() {
        // The page lights the screen itself; this is for a phone that does not let it open.
        PowerManager pm = getSystemService(PowerManager.class);
        if (pm == null) return;
        try {
            screenWake = pm.newWakeLock(PowerManager.SCREEN_BRIGHT_WAKE_LOCK
                    | PowerManager.ACQUIRE_CAUSES_WAKEUP, "jarvis:local-timer-screen");
            screenWake.setReferenceCounted(false);
            screenWake.acquire(SCREEN_WAKE_MS);
        } catch (Exception e) {
            Log.w(TAG, "could not light the screen: " + e.getMessage());
        }
    }

    private void silence() {
        soundingKey = "";
        if (player != null) {
            // From any state: release also ends the sound.
            player.release();
            player = null;
        }
        if (vibrator != null) {
            vibrator.cancel();
            vibrator = null;
        }
        if (screenWake != null) {
            if (screenWake.isHeld()) screenWake.release();
            screenWake = null;
        }
    }

    @Override
    public void onDestroy() {
        silence();
        if (instance == this) instance = null;
        super.onDestroy();
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }

    /** The last resort: Android plays this notification's own sound over and over until it is answered. */
    private static void ringThroughNotification(Context context, AlarmRings.Ring ring) {
        try {
            PushNotifier.ensureChannels(context);
            Notification n = notification(context, ring, PushCategories.channelId("timers", 5)).build();
            n.flags |= Notification.FLAG_INSISTENT;
            NotificationManager nm = context.getSystemService(NotificationManager.class);
            if (nm != null) nm.notify(NOTIFICATION_ID, n);
        } catch (Exception e) {
            Log.w(TAG, "could not ring through a notification: " + e.getMessage());
        }
    }

    static NotificationCompat.Builder notification(Context context, AlarmRings.Ring ring, String channel) {
        ensureChannel(context);
        String title = ring == null || ring.title.isEmpty() ? "Alarm" : ring.title;
        PendingIntent page = PendingIntent.getActivity(context, 0, AlarmRingActivity.intent(context),
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
        // Never setSilent here: Android opens no full-screen page for a silenced notification.
        NotificationCompat.Builder b = new NotificationCompat.Builder(context, channel)
                .setSmallIcon(PushCategories.icon("timers", 5))
                .setContentTitle(title)
                .setContentText("Rings until you answer it.")
                .setPriority(NotificationCompat.PRIORITY_MAX)
                .setCategory(NotificationCompat.CATEGORY_ALARM)
                .setVisibility(NotificationCompat.VISIBILITY_PUBLIC)
                .setOngoing(true)
                .setContentIntent(page)
                .setFullScreenIntent(page, true);
        if (ring != null) {
            b.addAction(button(context, ring, "Stop", AlarmRings.STOP))
                    .addAction(button(context, ring, "Snooze " + ring.snoozeMinutes + " min", AlarmRings.SNOOZE))
                    .addAction(button(context, ring, "+1 min", AlarmRings.ADD_MINUTE));
        }
        return b;
    }

    private static NotificationCompat.Action button(Context context, AlarmRings.Ring ring, String label,
                                                    String action) {
        Intent i = new Intent(context, LocalTimerReceiver.class)
                .setAction(LocalTimerReceiver.ACTION_ANSWER)
                // One data URI per ring and button, so an old button never answers a newer ring.
                .setData(Uri.fromParts("jarvis-ring", ring.key, action))
                .putExtra(LocalTimerReceiver.EXTRA_RING, ring.key)
                .putExtra(LocalTimerReceiver.EXTRA_ANSWER, action);
        PendingIntent pi = PendingIntent.getBroadcast(context, 0, i,
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
        return new NotificationCompat.Action.Builder(0, label, pi).setAuthenticationRequired(false).build();
    }

    private static void ensureChannel(Context context) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) return;
        NotificationManager nm = context.getSystemService(NotificationManager.class);
        if (nm == null) return;
        NotificationChannel c = new NotificationChannel(CHANNEL, "Ringing alarms", NotificationManager.IMPORTANCE_HIGH);
        c.setDescription("The Stop and Snooze buttons of an alarm that is ringing");
        c.setSound(null, null);
        c.enableVibration(false);
        c.setLockscreenVisibility(Notification.VISIBILITY_PUBLIC);
        nm.createNotificationChannel(c);
    }
}
