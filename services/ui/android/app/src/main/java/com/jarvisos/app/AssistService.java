package com.jarvisos.app;

import android.Manifest;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.pm.ServiceInfo;
import android.media.AudioDeviceCallback;
import android.media.AudioDeviceInfo;
import android.media.AudioFormat;
import android.media.AudioManager;
import android.media.AudioRecord;
import android.media.AudioRecordingConfiguration;
import android.media.MediaRecorder;
import android.media.audiofx.AcousticEchoCanceler;
import android.os.Build;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.os.SystemClock;
import android.util.Log;

import androidx.core.app.NotificationCompat;
import androidx.core.app.ServiceCompat;
import androidx.core.content.ContextCompat;

import java.io.ByteArrayOutputStream;
import java.util.ArrayDeque;
import java.util.Deque;
import java.util.List;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.ScheduledFuture;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;

/**
 * The phone as a satellite of the house, without a satellite: it hears a turn,
 * asks the gateway the same question an Echo would ask, and speaks the answer
 * sentence by sentence in the person's own voice.
 *
 * Why a foreground service of type {@code microphone}: Android only lets an app
 * hold the microphone off-screen that way, and the recognised "one moment"
 * needs the answer to arrive while the person is still looking at the phone.
 * The microphone is closed the instant a turn ends, so nothing is recorded while
 * the house is thinking or talking - except the barging-in check, which is
 * deliberate: talking over Jarvis has to stop it.
 *
 * Everything here is measured and decided by {@link VoiceTurnRules}, which is
 * plain Java and unit-tested; this class only moves bytes.
 */
public final class AssistService extends Service {

    private static final String TAG = "AssistService";
    static final String ACTION_TURN = "com.jarvisos.app.assist.TURN";
    static final String ACTION_STOP = "com.jarvisos.app.assist.STOP";
    static final String ACTION_STOP_SPEAKING = "com.jarvisos.app.assist.STOP_SPEAKING";
    static final String EXTRA_WAKE = "wake";
    static final String EXTRA_REASON = "reason";

    static final String STATE_IDLE = "idle";
    static final String STATE_LISTENING = "listening";
    static final String STATE_THINKING = "thinking";
    static final String STATE_SPEAKING = "speaking";

    static final String EV_STATE = "state";
    static final String EV_LEVEL = "level";
    static final String EV_TRANSCRIPT = "transcript";
    static final String EV_SENTENCE = "sentence";
    static final String EV_REPLY = "reply";
    static final String EV_ERROR = "error";

    /** One listener for the WebView (through the plugin); events carry their own type. */
    interface Listener {
        void onEvent(String type, String text, int level);
    }

    private static final CopyOnWriteArrayList<Listener> LISTENERS = new CopyOnWriteArrayList<>();
    private static volatile boolean running;
    private static volatile boolean capturing;
    private static volatile String state = STATE_IDLE;
    /** When the phone player last played or paused (elapsed realtime), for route diagnostics. */
    private static volatile long lastMediaAt;
    /** What the wake-word recorder is actually reading from, kept for the debug log. */
    private static volatile String capturedInput = "none";
    private static volatile int capturedInputType;
    private static volatile boolean capturedInputPinned;

    static void addListener(Listener listener) {
        if (listener != null) LISTENERS.addIfAbsent(listener);
    }

    static void removeListener(Listener listener) {
        LISTENERS.remove(listener);
    }

    static boolean running() {
        return running;
    }

    /** Whether the assistant has the microphone open right now. */
    static boolean isCapturing() {
        return capturing;
    }

    /**
     * The phone player calls this on every play, pause and resume. Its recent
     * use is what makes a Bluetooth capture worth repairing: with A2DP idle it
     * is easy for Android to leave the link in the call profile.
     */
    static void noteMediaActive() {
        lastMediaAt = SystemClock.elapsedRealtime();
    }

    /** The wake-word recorder's input and Bluetooth risk, for the resume diagnostics. */
    static String captureSummary() {
        long now = SystemClock.elapsedRealtime();
        boolean recent = WakeMicRules.mediaIsRecent(false, lastMediaAt, now);
        return "input=" + capturedInput
                + " type=" + WakeMicRules.inputTypeName(capturedInputType)
                + " pinned=" + (capturedInputPinned ? "yes" : "no")
                + " mediaRecent=" + (recent ? "yes" : "no");
    }

    static String state() {
        return state;
    }

    private static void emit(String type, String text, int level) {
        for (Listener listener : LISTENERS) {
            try {
                listener.onEvent(type, text == null ? "" : text, level);
            } catch (Exception ignored) {
                // a dead WebView must not stop the turn
            }
        }
    }

    private static void setState(String next) {
        state = next;
        emit(EV_STATE, next, 0);
    }

    private final ExecutorService work = Executors.newSingleThreadExecutor();
    /**
     * The "one moment" ack runs on its own timer, not on {@link #work}: that
     * executor carries the chat call, so sleeping on it delayed the answer by the
     * whole ack delay and fired the ack before chat had even started.
     */
    private final ScheduledExecutorService ack = Executors.newSingleThreadScheduledExecutor();
    private final AtomicBoolean alive = new AtomicBoolean(false);
    private final Deque<String> sentences = new ArrayDeque<>();
    private final Object sentenceLock = new Object();

    private VoiceClient client;
    private AssistPlayer player;
    private volatile AudioRecord record;
    /** The echo canceller on the capture, so Jarvis's own speaker is not heard as a question. */
    private AcousticEchoCanceler echoCanceler;
    /** Set while the canceller is attached: barge-in may then trust the room's own loudness. */
    private volatile boolean echoCancelled;
    private Thread capture;
    private Thread speaker;
    private final Object captureLock = new Object();
    private final Handler main = new Handler(Looper.getMainLooper());
    private AudioManager audio;
    private AudioDeviceCallback inputCallback;
    private AudioDeviceInfo pinnedInput;
    /** Android's mode when the current capture opened: tells a route we caused from a call's. */
    private volatile int modeAtCaptureStart = AudioManager.MODE_INVALID;
    private volatile boolean scoAtCaptureStart;
    private volatile long lastBuiltinRestartAt;
    /** The scheduled "one moment" line, cancelled the moment an answer exists. */
    private volatile ScheduledFuture<?> pendingAck;
    private volatile boolean wakeMode;
    private volatile int floor;
    private volatile String conversation = VoiceClient.newConversation();
    private volatile int spoken;
    private volatile boolean streamDone;
    private volatile String lastReply = "";
    private volatile long firstSentenceAt;
    /** When the line now playing started (elapsed realtime), so its first moment is never read as barge-in. */
    private volatile long playbackStartedAt;

    @Override
    public void onCreate() {
        super.onCreate();
        audio = (AudioManager) getSystemService(Context.AUDIO_SERVICE);
        client = new VoiceClient(this);
        player = new AssistPlayer(this);
        watchInputs();
        channel();
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        String action = intent == null ? ACTION_TURN : String.valueOf(intent.getAction());
        if (ACTION_STOP.equals(action)) {
            stopSelf();
            return START_NOT_STICKY;
        }
        if (ACTION_STOP_SPEAKING.equals(action)) {
            player.stop();
            // The rest of the answer dies with the stop: queued sentences that
            // stayed in the deque used to resume playing the moment the player
            // was free, which read as "stop" doing nothing.
            synchronized (sentenceLock) {
                sentences.clear();
                streamDone = false;
                sentenceLock.notifyAll();
            }
            cancelAck();
            if (!wakeMode) stopSelf();
            return START_NOT_STICKY;
        }
        wakeMode = intent != null && intent.getBooleanExtra(EXTRA_WAKE, false);
        if (!alive.get()) {
            alive.set(true);
            running = true;
            foreground();
            startCapture();
            // Started here rather than in onCreate: the loop only runs while a
            // turn is alive, and a speaker created before that spun at 100% CPU.
            startSpeaker();
        }
        beginTurn();
        return START_NOT_STICKY;
    }

    @Override
    public void onDestroy() {
        alive.set(false);
        running = false;
        wakeMode = false;
        cancelAck();
        stopCapture();
        unwatchInputs();
        if (player != null) player.stop();
        // The speaker waits on this lock: without the wake-up it never sees the
        // service go away, and a thread left waiting holds its line forever.
        synchronized (sentenceLock) {
            sentences.clear();
            streamDone = true;
            sentenceLock.notifyAll();
        }
        if (speaker != null) {
            speaker.interrupt();
            speaker = null;
        }
        work.shutdownNow();
        ack.shutdownNow();
        setState(STATE_IDLE);
        super.onDestroy();
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }

    // ---- the turn -----------------------------------------------------------

    private void beginTurn() {
        if (!alive.get()) return;
        cancelAck();
        synchronized (sentenceLock) {
            sentences.clear();
        }
        streamDone = false;
        lastReply = "";
        firstSentenceAt = 0;
        spoken = 0;
        setState(STATE_LISTENING);
    }

    /** Drop a "one moment" line that has not been said yet. */
    private void cancelAck() {
        ScheduledFuture<?> pending = pendingAck;
        pendingAck = null;
        if (pending != null) pending.cancel(false);
    }

    /** A finished recording: words, then the house, then the answer as it is written. */
    private void finishTurn(byte[] pcm) {
        setState(STATE_THINKING);
        // The spoken turn is over: nothing should stay on the headset's call profile.
        releaseTurnProfile();
        byte[] wav = VoiceWav.wav(pcm, VoiceTurnRules.RATE);
        work.execute(() -> {
            String text;
            try {
                text = client.listen(wav);
            } catch (Exception e) {
                emit(EV_ERROR, VoiceTurnRules.ack(VoiceTurnRules.Ack.OFFLINE), 0);
                backToIdle();
                return;
            }
            if (text.isEmpty()) {
                say(VoiceTurnRules.ack(VoiceTurnRules.Ack.EMPTY));
                backToIdle();
                return;
            }
            emit(EV_TRANSCRIPT, text, 0);
            if (VoiceTurnRules.stopPhrase(text)) {
                player.stop();
                emit(EV_REPLY, "Stopped.", 0);
                backToIdle();
                return;
            }
            if (wakeMode && !VoiceTurnRules.wake(text, wakePhrase())) {
                // Nothing was asked; keep the microphone open and wait again.
                beginTurn();
                return;
            }
            ask(VoiceTurnRules.withoutWake(text, wakePhrase()));
        });
    }

    private void ask(String question) {
        firstSentenceAt = 0;
        // Never silence: if the house has not started answering in a moment, say so.
        // On the timer executor, so it neither delays nor blocks the chat call.
        cancelAck();
        pendingAck = ack.schedule(() -> {
            if (firstSentenceAt == 0 && alive.get()) {
                say(VoiceTurnRules.ack(VoiceTurnRules.Ack.THINKING));
            }
        }, 900, TimeUnit.MILLISECONDS);
        work.execute(() -> client.chat(question, conversation, new VoiceClient.Stream() {
            @Override
            public void sentence(String said) {
                if (firstSentenceAt == 0) {
                    firstSentenceAt = SystemClock.elapsedRealtime();
                    cancelAck();
                }
                queue(said);
            }

            @Override
            public void done(String reply) {
                cancelAck();
                lastReply = reply == null ? "" : reply;
                emit(EV_REPLY, lastReply, 0);
                streamDone = true;
                synchronized (sentenceLock) {
                    sentenceLock.notifyAll();
                }
            }

            @Override
            public void failed(String reason) {
                cancelAck();
                if (VoiceClient.signInProblem(reason)) {
                    emit(EV_ERROR, "Sign in to Jarvis again on this phone.", 0);
                } else if (firstSentenceAt == 0) {
                    emit(EV_ERROR, VoiceTurnRules.ack(VoiceTurnRules.Ack.NO_ANSWER), 0);
                }
                streamDone = true;
                synchronized (sentenceLock) {
                    sentenceLock.notifyAll();
                }
            }
        }));
    }

    /** One sentence ready to say; the speaker thread turns it into audio and plays it. */
    private void queue(String said) {
        if (said == null || said.trim().isEmpty()) return;
        synchronized (sentenceLock) {
            sentences.addLast(said.trim());
            sentenceLock.notifyAll();
        }
    }

    private void say(String line) {
        if (line == null || line.trim().isEmpty()) return;
        queue(line);
    }

    /**
     * Speaks queued sentences in order. Every line is fetched while the previous
     * one is playing, so the pause between sentences is the audio's own, not the
     * network's.
     */
    private void startSpeaker() {
        if (speaker != null) return;
        speaker = new Thread(() -> {
            // `&&`, not `||`: with `||` the loop kept spinning as soon as the
            // service went away - a busy thread burning the battery and the CPU
            // (and a UI that eventually stops responding).
            while (alive.get() && !Thread.currentThread().isInterrupted()) {
                String line;
                synchronized (sentenceLock) {
                    while (sentences.isEmpty() && !streamDone && alive.get()) {
                        try {
                            sentenceLock.wait(400);
                        } catch (InterruptedException e) {
                            return;
                        }
                    }
                    if (!alive.get()) return;
                    line = sentences.pollFirst();
                    if (line == null) {
                        if (streamDone && alive.get()) {
                            afterAnswer();
                        }
                        streamDone = false;
                        continue;
                    }
                }
                byte[] wav;
                try {
                    wav = client.speak(line);
                } catch (Exception e) {
                    VoiceClient.log("could not speak a line: " + e.getMessage());
                    continue;
                }
                if (wav.length <= VoiceWav.HEADER_BYTES || !alive.get()) continue;
                spoken++;
                setState(STATE_SPEAKING);
                emit(EV_SENTENCE, line, 0);
                CountDownLatch finished = new CountDownLatch(1);
                playbackStartedAt = SystemClock.elapsedRealtime();
                if (player.play(wav, finished::countDown)) {
                    try {
                        finished.await(60, TimeUnit.SECONDS);
                    } catch (InterruptedException e) {
                        return;
                    }
                }
            }
        }, "assist-speaker");
        speaker.setDaemon(true);
        speaker.start();
    }

    /** After the last word: listen again if it asked something, else let go. */
    private void afterAnswer() {
        boolean followUp = lastReply.trim().endsWith("?");
        if (wakeMode || followUp) {
            beginTurn();
        } else {
            stopSelf();
        }
    }

    private void backToIdle() {
        if (wakeMode) {
            beginTurn();
        } else {
            stopSelf();
        }
    }

    private String wakePhrase() {
        String phrase = getSharedPreferences(VoiceClient.PREFS, MODE_PRIVATE)
                .getString("jarvis_wake_phrase", "hey jarvis");
        return phrase == null || phrase.trim().isEmpty() ? "hey jarvis" : phrase.trim();
    }

    // ---- the microphone -----------------------------------------------------

    private boolean hasMic() {
        return ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO)
                == PackageManager.PERMISSION_GRANTED;
    }

    /** Attach Android's echo canceller to the capture when this phone has one. */
    private void attachEchoCanceler(AudioRecord active) {
        echoCancelled = false;
        if (echoCanceler != null) {
            try {
                echoCanceler.release();
            } catch (Exception ignored) {
                // released already
            }
            echoCanceler = null;
        }
        try {
            if (!AcousticEchoCanceler.isAvailable()) return;
            AcousticEchoCanceler aec = AcousticEchoCanceler.create(active.getAudioSessionId());
            if (aec == null) return;
            echoCanceler = aec;
            echoCancelled = true;
        } catch (Exception e) {
            Log.w(TAG, "wake word: could not attach the echo canceller: " + e.getMessage());
        }
    }

    private void startCapture() {
        if (!hasMic()) {
            emit(EV_ERROR, "Jarvis needs the microphone.", 0);
            stopSelf();
            return;
        }
        int min = AudioRecord.getMinBufferSize(VoiceTurnRules.RATE, AudioFormat.CHANNEL_IN_MONO,
                AudioFormat.ENCODING_PCM_16BIT);
        int buffer = Math.max(min, VoiceTurnRules.FRAME_BYTES * 8);
        synchronized (captureLock) {
            try {
                record = new AudioRecord.Builder()
                        .setAudioSource(MediaRecorder.AudioSource.VOICE_RECOGNITION)
                        .setAudioFormat(new AudioFormat.Builder()
                                .setEncoding(AudioFormat.ENCODING_PCM_16BIT)
                                .setSampleRate(VoiceTurnRules.RATE)
                                .setChannelMask(AudioFormat.CHANNEL_IN_MONO)
                                .build())
                        .setBufferSizeInBytes(buffer)
                        .build();
                // Cancel the phone's own speaker out of the capture: without this
                // Jarvis hears his own answer and cuts himself off mid-sentence.
                attachEchoCanceler(record);
                // Reading a Bluetooth microphone can move the link to the call
                // profile, which takes A2DP (the phone player) away. Listen on
                // the phone's own mic; only a spoken turn may ever use the headset.
                modeAtCaptureStart = audio == null ? AudioManager.MODE_INVALID : audio.getMode();
                scoAtCaptureStart = audio != null && audio.isBluetoothScoOn();
                pinToBuiltinMic(record);
                record.startRecording();
                capturing = true;
                refreshInputRoute();
            } catch (Exception e) {
                releaseRecord();
                emit(EV_ERROR, "Jarvis could not open the microphone.", 0);
                stopSelf();
                return;
            }
        }
        capture = new Thread(this::captureLoop, "assist-capture");
        capture.setDaemon(true);
        capture.start();
        // Android sometimes settles the route just after startRecording(): look
        // once more, shortly, and move to the phone mic if it chose Bluetooth.
        main.postDelayed(this::onInputsChanged, 500);
    }

    private void stopCapture() {
        capturing = false;
        synchronized (captureLock) {
            // Ask before releasing: getActiveRecordingConfigurations() counts this
            // recorder too, and "more than one" is what says a call owns the route.
            releaseTurnProfile();
            releaseRecord();
        }
        if (capture != null) {
            capture.interrupt();
            capture = null;
        }
    }

    private void releaseRecord() {
        AudioRecord active = record;
        record = null;
        if (echoCanceler != null) {
            try {
                echoCanceler.release();
            } catch (Exception ignored) {
                // released already
            }
            echoCanceler = null;
        }
        echoCancelled = false;
        if (active == null) return;
        try {
            active.stop();
        } catch (Exception ignored) {
            // never started
        }
        try {
            active.release();
        } catch (Exception ignored) {
            // released already
        }
    }

    // ---- keeping the wake word off the Bluetooth link ----------------------

    private void watchInputs() {
        if (audio == null) return;
        inputCallback = new AudioDeviceCallback() {
            @Override
            public void onAudioDevicesAdded(AudioDeviceInfo[] addedDevices) {
                onInputsChanged();
            }

            @Override
            public void onAudioDevicesRemoved(AudioDeviceInfo[] removedDevices) {
                onInputsChanged();
            }
        };
        try {
            audio.registerAudioDeviceCallback(inputCallback, main);
        } catch (Exception e) {
            Log.w(TAG, "could not watch microphone routes: " + e.getMessage());
        }
    }

    private void unwatchInputs() {
        if (audio == null || inputCallback == null) return;
        try {
            audio.unregisterAudioDeviceCallback(inputCallback);
        } catch (Exception ignored) {
            // Already gone.
        }
        inputCallback = null;
        main.removeCallbacksAndMessages(null);
    }

    /** A headset appeared or went away: put the recorder back on the phone mic if needed. */
    private void onInputsChanged() {
        AudioRecord active = record;
        if (active == null) {
            refreshInputRoute();
            return;
        }
        // Re-apply the preference too: a new device list can drop the old request.
        pinToBuiltinMic(active);
        refreshInputRoute();
        if (!alive.get()) return;
        AudioDeviceInfo routed = routedInput(active);
        AudioDeviceInfo builtin = builtinMic();
        long now = SystemClock.elapsedRealtime();
        boolean media = WakeMicRules.mediaIsRecent(
                audio != null && audio.isMusicActive(), lastMediaAt, now);
        if (routed != null
                && WakeMicRules.shouldRestartOnBuiltin(routed.getType(), builtin != null, media)
                && WakeMicRules.mayRestartAgain(lastBuiltinRestartAt, now)) {
            lastBuiltinRestartAt = now;
            restartOnBuiltinMic("Android routed listening to "
                    + WakeMicRules.inputTypeName(routed.getType()));
        }
    }

    private void restartOnBuiltinMic(String why) {
        if (!alive.get()) return;
        Log.i(TAG, "wake word: restarting capture on the phone mic (" + why + ")");
        stopCapture();
        if (alive.get()) startCapture();
    }

    private void pinToBuiltinMic(AudioRecord active) {
        AudioDeviceInfo builtin = builtinMic();
        pinnedInput = null;
        if (active == null || !WakeMicRules.shouldPinBuiltinMic(builtin != null)) return;
        try {
            if (active.setPreferredDevice(builtin)) {
                pinnedInput = builtin;
            } else {
                Log.w(TAG, "wake word: Android refused the phone microphone");
            }
        } catch (Exception e) {
            Log.w(TAG, "wake word: could not pin the phone microphone: " + e.getMessage());
        }
    }

    private AudioDeviceInfo builtinMic() {
        if (audio == null) return null;
        try {
            for (AudioDeviceInfo device : audio.getDevices(AudioManager.GET_DEVICES_INPUTS)) {
                if (device != null && device.getType() == AudioDeviceInfo.TYPE_BUILTIN_MIC) {
                    return device;
                }
            }
        } catch (Exception e) {
            // No readable inputs: the recorder will use the system default.
        }
        return null;
    }

    private static AudioDeviceInfo routedInput(AudioRecord active) {
        if (active == null) return null;
        try {
            return active.getRoutedDevice();
        } catch (Exception e) {
            return null;
        }
    }

    private void refreshInputRoute() {
        AudioRecord active = record;
        AudioDeviceInfo routed = routedInput(active);
        int type = routed == null ? 0 : routed.getType();
        String name = routed == null ? "none" : productName(routed);
        boolean pinned = active != null && pinnedInput != null;
        if (name.equals(capturedInput) && type == capturedInputType
                && pinned == capturedInputPinned) {
            return;
        }
        capturedInput = name;
        capturedInputType = type;
        capturedInputPinned = pinned;
        Log.i(TAG, "wake word: " + captureSummary());
    }

    private static String productName(AudioDeviceInfo device) {
        try {
            CharSequence name = device.getProductName();
            return name == null || name.length() == 0 ? "unnamed" : name.toString();
        } catch (Exception e) {
            return "unnamed";
        }
    }

    /**
     * The capture is over. If Android put the link into communication mode or
     * started SCO while this listener was recording (and no other app is
     * recording now), put media back on A2DP. A mode that was already there
     * before listening belongs to a real call and is never touched.
     */
    private void releaseTurnProfile() {
        AudioManager manager = audio;
        if (manager == null || modeAtCaptureStart == AudioManager.MODE_INVALID) return;
        try {
            int mode = manager.getMode();
            if (mode == AudioManager.MODE_IN_CALL) return;
            boolean communication = mode == AudioManager.MODE_IN_COMMUNICATION;
            boolean sco = manager.isBluetoothScoOn();
            boolean appeared = (communication
                    && modeAtCaptureStart != AudioManager.MODE_IN_COMMUNICATION)
                    || (sco && !scoAtCaptureStart);
            if (!WakeMicRules.shouldReleaseCallProfile(
                    communication, sco, appeared, anotherRecorderActive(manager))) {
                return;
            }
            Log.i(TAG, "wake word: releasing the call profile after listening");
            manager.setMode(AudioManager.MODE_NORMAL);
            manager.stopBluetoothSco();
            manager.setBluetoothScoOn(false);
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                manager.clearCommunicationDevice();
            }
        } catch (Exception e) {
            Log.w(TAG, "wake word: could not release the call profile: " + e.getMessage());
        }
    }

    /** A live call (or another recorder) owns the route; never take it from them. */
    private static boolean anotherRecorderActive(AudioManager manager) {
        try {
            List<AudioRecordingConfiguration> configs = manager.getActiveRecordingConfigurations();
            return configs != null && configs.size() > 1;
        } catch (Exception e) {
            // Unreadable: assume someone else might own it.
            return true;
        }
    }

    /**
     * Twenty milliseconds at a time: is this speech, has the turn ended, and is
     * someone talking over the answer. The pre-roll keeps the first syllable,
     * which is the one a threshold always clips.
     */
    private void captureLoop() {
        byte[] frame = new byte[VoiceTurnRules.FRAME_BYTES];
        Deque<byte[]> preRoll = new ArrayDeque<>();
        ByteArrayOutputStream turn = new ByteArrayOutputStream();
        int speechMs = 0;
        int silenceMs = 0;
        int totalMs = 0;
        int loudMs = 0;
        while (alive.get() && !Thread.currentThread().isInterrupted()) {
            // Take the recorder once: a restart on a route change releases this
            // one while the thread is still in read(), and the thread must not
            // start reading from the new recorder instead.
            AudioRecord active = record;
            if (active == null) break;
            int read;
            try {
                read = active.read(frame, 0, frame.length);
            } catch (Exception e) {
                break;
            }
            if (read <= 0) {
                if (active != record || !alive.get()) break;
                continue;
            }
            int rms = VoiceWav.rms(frame, 0, read);
            floor = VoiceTurnRules.nextFloor(floor, rms);
            boolean loud = VoiceTurnRules.speech(rms, floor);
            emit(EV_LEVEL, "", Math.min(100, rms / 40));

            if (STATE_SPEAKING.equals(state)) {
                loudMs = loud ? loudMs + VoiceTurnRules.FRAME_MS : 0;
                if (VoiceTurnRules.bargeIn(loudMs)) {
                    // A line's first 350 ms is the speaker settling, not a person
                    // talking over the answer, and without an echo canceller the
                    // frame has to clear Jarvis's own output by a wide margin.
                    // Both keep him from cutting himself off mid-sentence.
                    long sinceStart = SystemClock.elapsedRealtime() - playbackStartedAt;
                    boolean clearOfOwnVoice = echoCancelled
                            || rms > Math.max(VoiceTurnRules.MIN_SPEECH_RMS * 3, floor * 4);
                    if (sinceStart >= 350 && clearOfOwnVoice) {
                        // Talking over the answer wins: stop, and hear the new question.
                        player.stop();
                        loudMs = 0;
                        speechMs = 0;
                        silenceMs = 0;
                        totalMs = 0;
                        turn.reset();
                        preRoll.clear();
                        setState(STATE_LISTENING);
                    }
                }
                continue;
            }

            if (!alive.get()) break;
            if (!STATE_LISTENING.equals(state)) {
                speechMs = 0;
                silenceMs = 0;
                totalMs = 0;
                turn.reset();
                preRoll.clear();
                continue;
            }

            totalMs += VoiceTurnRules.FRAME_MS;
            if (speechMs == 0) {
                preRoll.addLast(java.util.Arrays.copyOf(frame, read));
                while (preRoll.size() > 15) preRoll.removeFirst();
            }
            if (loud) {
                if (speechMs == 0) {
                    for (byte[] kept : preRoll) turn.write(kept, 0, kept.length);
                    preRoll.clear();
                }
                speechMs += VoiceTurnRules.FRAME_MS;
                silenceMs = 0;
                turn.write(frame, 0, read);
            } else if (speechMs > 0) {
                silenceMs += VoiceTurnRules.FRAME_MS;
                turn.write(frame, 0, read);
            }

            if (speechMs >= VoiceTurnRules.MIN_SPEECH_MS && VoiceTurnRules.endOfTurn(speechMs, silenceMs, totalMs)) {
                byte[] pcm = turn.toByteArray();
                turn.reset();
                preRoll.clear();
                speechMs = 0;
                silenceMs = 0;
                totalMs = 0;
                finishTurn(pcm);
            } else if (VoiceTurnRules.nothingHeard(speechMs) && totalMs > 8000) {
                // Nothing said: with the wake word on, keep waiting quietly.
                if (!wakeMode) {
                    emit(EV_ERROR, VoiceTurnRules.ack(VoiceTurnRules.Ack.EMPTY), 0);
                    stopSelf();
                }
                turn.reset();
                speechMs = 0;
                silenceMs = 0;
                totalMs = 0;
                preRoll.clear();
            }
        }
    }

    // ---- the notification ---------------------------------------------------

    private void channel() {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) return;
        NotificationManager manager = getSystemService(NotificationManager.class);
        if (manager == null || manager.getNotificationChannel("voice_assistant") != null) return;
        NotificationChannel channel = new NotificationChannel("voice_assistant", "Jarvis listening",
                NotificationManager.IMPORTANCE_LOW);
        channel.setDescription("Shown while Jarvis is listening or answering");
        channel.setShowBadge(false);
        manager.createNotificationChannel(channel);
    }

    private void foreground() {
        // The notification opened nothing: it carried an extra key no reader has
        // ("open" instead of PushNotifier.EXTRA_OPEN_PATH), and "/assistant" is not
        // a page. Both fixed, so tapping it lands on the assistant screen.
        Intent open = AssistActivity.askJarvis(this);
        PendingIntent pending = PendingIntent.getActivity(this, 0, open,
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
        Notification notification = new NotificationCompat.Builder(this, "voice_assistant")
                .setSmallIcon(android.R.drawable.ic_btn_speak_now)
                .setContentTitle("Jarvis")
                .setContentText(wakeMode ? "Listening for \"Hey Jarvis\"" : "Listening")
                .setContentIntent(pending)
                .setOngoing(true)
                .setSilent(true)
                .setPriority(NotificationCompat.PRIORITY_LOW)
                .build();
        int type = Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q
                ? ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE : 0;
        ServiceCompat.startForeground(this, 7711, notification, type);
    }

    static void turn(Context context, boolean wake) {
        Intent intent = new Intent(context, AssistService.class);
        intent.setAction(ACTION_TURN);
        intent.putExtra(EXTRA_WAKE, wake);
        ContextCompat.startForegroundService(context, intent);
    }

    static void stopSpeaking(Context context) {
        Intent intent = new Intent(context, AssistService.class);
        intent.setAction(ACTION_STOP_SPEAKING);
        ContextCompat.startForegroundService(context, intent);
    }

    static void stop(Context context) {
        context.stopService(new Intent(context, AssistService.class));
        running = false;
        state = STATE_IDLE;
        Log.d(TAG, "stopped");
    }
}
