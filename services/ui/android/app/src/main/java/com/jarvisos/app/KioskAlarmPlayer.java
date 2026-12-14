package com.jarvisos.app;

import android.content.Context;
import android.media.AudioAttributes;
import android.media.AudioFormat;
import android.media.AudioTrack;
import android.os.PowerManager;
import android.os.SystemClock;
import android.util.Log;

/**
 * Native looping alarm/timer chime for kiosk hardware.
 *
 * <p>Synthesizes a pleasant dual-tone PCM chime (16 kHz mono) played through an
 * {@link AudioTrack} with {@link AudioAttributes#USAGE_ALARM}. While ringing it
 * ducks {@link MediaPlaybackService} and holds a partial {@link
 * PowerManager.WakeLock} capped at a safe 5-minute maximum so it can never leak
 * the battery forever. {@link #stop()} restores ducking and releases everything.
 */
public final class KioskAlarmPlayer {

    private static final String TAG = "KioskAlarmPlayer";
    private static final int SAMPLE_RATE = 16000;
    private static final int CHANNEL_CONFIG = AudioFormat.CHANNEL_OUT_MONO;
    private static final int ENCODING = AudioFormat.ENCODING_PCM_16BIT;
    private static final double TWO_PI = 2.0 * Math.PI;
    /** Never hold the wake lock longer than this. */
    private static final long WAKE_LOCK_TIMEOUT_MS = 5 * 60 * 1000;
    /** Alarm duck gain for media playback while ringing. */
    private static final float ALARM_DUCK_GAIN = 0.15f;

    /** 880 Hz + 1108.7 Hz gentle pulsed alarm chime. */
    private static final float ALARM_FREQ_1 = 880.0f;
    private static final float ALARM_FREQ_2 = 1108.7f;
    /** Crisp 784 Hz timer double-beep. */
    private static final float TIMER_FREQ = 784.0f;

    private final Context context;
    private AudioTrack track;
    private Thread renderThread;
    private volatile boolean running;
    private String currentTimerId;
    private String currentKind;
    private PowerManager.WakeLock wakeLock;

    public KioskAlarmPlayer(Context context) {
        this.context = context.getApplicationContext();
    }

    /** The timer id currently ringing, or {@code null} when silent. */
    public String currentTimerId() {
        return currentTimerId;
    }

    /** Whether a ring is currently active. */
    public boolean isRinging() {
        return running;
    }

    /**
     * Start ringing. Stops any existing ring first. Ducks media and acquires a
     * time-capped partial wake lock so the alarm is audible with the screen off.
     */
    public synchronized void start(String timerId, String title, String kind) {
        stop();
        currentTimerId = timerId;
        currentKind = kind;
        // Duck media so the alarm is clearly heard.
        MediaPlaybackService.setDucked(true, ALARM_DUCK_GAIN);
        acquireWakeLock();
        createAndPlay();
        running = true;
        renderThread = new Thread(this::renderLoop, "kiosk-alarm");
        renderThread.setDaemon(true);
        renderThread.start();
    }

    /** Stop ringing, restore media ducking and release the wake lock. */
    public synchronized void stop() {
        running = false;
        Thread t = renderThread;
        renderThread = null;
        if (t != null) {
            t.interrupt();
            try { t.join(500); } catch (InterruptedException e) { Thread.currentThread().interrupt(); }
        }
        try {
            releaseTrack();
        } finally {
            // Always restore ducking and release the wake lock, even if releasing
            // the track throws (M-3).
            MediaPlaybackService.setDucked(false, 1.0f);
            releaseWakeLock();
        }
        currentTimerId = null;
        currentKind = null;
    }

    private void createAndPlay() {
        int minBuffer = AudioTrack.getMinBufferSize(SAMPLE_RATE, CHANNEL_CONFIG, ENCODING);
        if (minBuffer < 0) minBuffer = SAMPLE_RATE * 2 * 2;
        AudioAttributes attrs = new AudioAttributes.Builder()
                .setUsage(AudioAttributes.USAGE_ALARM)
                .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION)
                .build();
        AudioFormat format = new AudioFormat.Builder()
                .setEncoding(ENCODING)
                .setSampleRate(SAMPLE_RATE)
                .setChannelMask(CHANNEL_CONFIG)
                .build();
        track = new AudioTrack.Builder()
                .setAudioAttributes(attrs)
                .setAudioFormat(format)
                .setBufferSizeInBytes(Math.max(minBuffer * 2, SAMPLE_RATE * 2 * 2))
                .setTransferMode(AudioTrack.MODE_STREAM)
                .build();
        track.play();
    }

    private void renderLoop() {
        int bufferSize = track == null ? 0 : AudioTrack.getMinBufferSize(SAMPLE_RATE, CHANNEL_CONFIG, ENCODING);
        if (bufferSize < 0) bufferSize = SAMPLE_RATE * 2 / 5;
        byte[] pcm = new byte[bufferSize];
        double phase1 = 0.0;
        double phase2 = 0.0;
        final boolean isAlarm = "alarm".equals(currentKind);
        final double f1 = isAlarm ? ALARM_FREQ_1 : TIMER_FREQ;
        final double f2 = isAlarm ? ALARM_FREQ_2 : TIMER_FREQ;
        final double step1 = TWO_PI * f1 / SAMPLE_RATE;
        final double step2 = TWO_PI * f2 / SAMPLE_RATE;
        long pulseStart = SystemClock.elapsedRealtime();
        final double periodMs = isAlarm ? 1000.0 : 1400.0;
        while (running && !Thread.currentThread().isInterrupted()) {
            long now = SystemClock.elapsedRealtime();
            double cycle = ((now - pulseStart) % (long) periodMs) / periodMs;
            double env = envelope(cycle, isAlarm);
            int n = pcm.length / 2;
            for (int i = 0; i < n; i++) {
                double sample = (Math.sin(phase1) + Math.sin(phase2)) / 2.0;
                sample *= env * 0.5;
                short s = (short) (sample * 32767.0);
                pcm[i * 2] = (byte) (s & 0xFF);
                pcm[i * 2 + 1] = (byte) ((s >> 8) & 0xFF);
                phase1 += step1;
                if (phase1 >= TWO_PI) phase1 -= TWO_PI;
                phase2 += step2;
                if (phase2 >= TWO_PI) phase2 -= TWO_PI;
            }
            try {
                if (track != null) track.write(pcm, 0, pcm.length);
            } catch (Exception e) {
                Log.w(TAG, "alarm write failed: " + e.getMessage());
                break;
            }
        }
    }

    private static double envelope(double cycle, boolean isAlarm) {
        if (isAlarm) {
            // Gentle pulse: 0.5s on, 0.5s off.
            return cycle < 0.5 ? cycle * 2.0 : (1.0 - cycle) * 2.0;
        }
        // Timer double beep within a 1.4 s cycle: on, off, on, off.
        if (cycle < 0.143) return 1.0;
        if (cycle < 0.286) return 0.0;
        if (cycle < 0.429) return 1.0;
        return 0.0;
    }

    private void acquireWakeLock() {
        try {
            PowerManager pm = (PowerManager) context.getSystemService(Context.POWER_SERVICE);
            if (pm != null && wakeLock == null) {
                wakeLock = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "jarvis:kiosk-alarm");
                wakeLock.setReferenceCounted(false);
                wakeLock.acquire(WAKE_LOCK_TIMEOUT_MS);
            }
        } catch (Exception e) {
            Log.w(TAG, "could not hold wake lock for alarm: " + e.getMessage());
        }
    }

    private void releaseWakeLock() {
        if (wakeLock != null) {
            try {
                if (wakeLock.isHeld()) wakeLock.release();
            } catch (Exception ignored) {}
            wakeLock = null;
        }
    }

    private void releaseTrack() {
        AudioTrack t = track;
        track = null;
        if (t == null) return;
        try {
            t.pause();
            t.flush();
            t.release();
        } catch (Exception ignored) {}
    }
}
