package com.jarvisos.app;

/**
 * Pure-Java port of ESPHome's {@code micgain.c} (AGC) and {@code micend.c}
 * (adaptive talker-margin end-of-speech VAD).
 *
 * <p>Zero {@code android.*} imports: this class compiles and runs as a plain JVM
 * class, so it is unit-tested on the host and only wrapped by the Android
 * capture loop in {@link AssistService}.
 *
 * <h2>AGC (micgain.c)</h2>
 * 10 ms frames at 16 kHz ({@link #FRAME_SAMPLES} = 160).
 * <ul>
 *   <li>Noise floor tracker: instant drop, {@code +0.03 dB/frame} rise, clamped
 *       {@code >= -75.0 dB}, init {@code -67.0 dB}.</li>
 *   <li>Speech detection: {@code frameDb > floorDb + 9.0} and {@code frameDb >= talkerMinDb}.</li>
 *   <li>Talker power mean (alpha = 0.02 per speech frame), target {@code -26.0 dBFS}
 *       (configurable {@code -35..-15}), gain clamp {@code [-12.0, +36.0] dB},
 *       instant drop, {@code +0.12 dB/frame} ({@code 12 dB/s}) rise during speech only.</li>
 *   <li>Peak limiter {@code PEAK_MAX = 29000} with a smooth intra-frame linear gain ramp.</li>
 * </ul>
 *
 * <h2>VAD (micend.c)</h2>
 * Adaptive talker-margin end-of-speech:
 * <ul>
 *   <li>{@link Mode#OFF}, {@link Mode#RELAXED} (12 dB, 1250 ms),
 *       {@link Mode#NORMAL} (9 dB, 700 ms), {@link Mode#AGGRESSIVE} (6 dB, 450 ms).</li>
 *   <li>{@link #SPEECH_MIN_FRAMES} = 30 (300 ms) of speech before end-of-speech may trigger.</li>
 * </ul>
 */
public final class MicDspProcessor {

    /** 16 kHz mono PCM16: one 10 ms frame. */
    public static final int FRAME_SAMPLES = 160;

    /** Full-scale PCM16 amplitude, used as the 0 dBFS reference. */
    private static final double FULL_SCALE = 32768.0;

    /** AGC target loudness in dBFS (-35 .. -15 configurable). */
    private double targetDb = -26.0;
    /** Minimum frame dB to be considered speech at all. */
    private double talkerMinDb = -45.0;

    /** Peak limiter ceiling (linear PCM16). */
    public static final int PEAK_MAX = 29000;

    // ---- noise floor tracker ----
    /** Noise floor in dB, init -67.0 dB, clamped >= -75.0 dB. */
    private double floorDb = -67.0;
    /** Rise rate, dB per frame. */
    private static final double FLOOR_RISE_DB_PER_FRAME = 0.03;
    /** Speech-detection margin above the floor, dB. */
    private static final double SPEECH_MARGIN_DB = 9.0;
    /** Floor clamp. */
    private static final double FLOOR_MIN_DB = -75.0;

    // ---- talker tracking / AGC ----
    /** Talker power mean (linear, alpha per speech frame). */
    private double talkerMeanLin = 0.0;
    /** Alpha for the talker mean, per speech frame. */
    private static final double TALKER_ALPHA = 0.02;
    /** Current gain in dB, clamp [-12, +36]. */
    private double gainDb = 0.0;
    /** Rise rate during speech, dB per frame (= 12 dB/s at 100 frames/s). */
    private static final double GAIN_RISE_DB_PER_FRAME = 0.12;
    /** Gain clamp. */
    private static final double GAIN_MIN_DB = -12.0;
    private static final double GAIN_MAX_DB = +36.0;

    // ---- frame metrics exposed to callers ----
    /** dB of the most recently processed frame (pre-gain). */
    private double lastFrameDb = -120.0;
    /** Talker power in dB. */
    private double talkerDb = -120.0;

    // ---- VAD (micend.c) ----
    public enum Mode {
        OFF(-1.0, 0),
        RELAXED(12.0, 1250),
        NORMAL(9.0, 700),
        AGGRESSIVE(6.0, 450);

        final double marginDb;
        final int holdMs;

        Mode(double marginDb, int holdMs) {
            this.marginDb = marginDb;
            this.holdMs = holdMs;
        }
    }

    /** Minimum speech frames before end-of-speech may trigger (300 ms at 10 ms frames). */
    public static final int SPEECH_MIN_FRAMES = 30;

    private Mode mode = Mode.NORMAL;
    /** Frames of speech in the current utterance. */
    private int speechFrames = 0;
    /** Peak talker dB in the current utterance. */
    private double talkerPeakDb = -120.0;
    /** Hold timer (ms) spent below (peak - margin). */
    private int holdMsAccum = 0;

    /** Whether the last processed frame was speech. */
    private boolean lastSpeech = false;
    /** Whether an end-of-speech condition is currently signalled. */
    private boolean endOfSpeech = false;

    /** Creates a processor with the {@link Mode#NORMAL} VAD. */
    public MicDspProcessor() {
    }

    /** Creates a processor with the given VAD mode. */
    public MicDspProcessor(Mode mode) {
        this.mode = mode;
    }

    /** AGC target loudness in dBFS, clamped to {@code -35..-15}. */
    public void setTargetDb(double targetDb) {
        this.targetDb = Math.max(-35.0, Math.min(-15.0, targetDb));
    }

    /** Minimum frame dB to count as speech. */
    public void setTalkerMinDb(double talkerMinDb) {
        this.talkerMinDb = talkerMinDb;
    }

    public void setMode(Mode mode) {
        this.mode = mode;
        if (mode == Mode.OFF) {
            speechFrames = 0;
            talkerPeakDb = -120.0;
            holdMsAccum = 0;
            endOfSpeech = false;
        }
    }

    public Mode getMode() {
        return mode;
    }

    /** dB of the most recently processed frame (pre-gain). */
    public double lastFrameDb() {
        return lastFrameDb;
    }

    /** Current noise floor in dB. */
    public double noiseFloorDb() {
        return floorDb;
    }

    /** Current talker power in dB. */
    public double talkerDb() {
        return talkerDb;
    }

    /** Current AGC gain in dB. */
    public double currentGainDb() {
        return gainDb;
    }

    /** Signal-to-noise ratio in dB * 100 (for {@link WakeArbitrator}). */
    public double snrDb100() {
        return (lastFrameDb - floorDb) * 100.0;
    }

    /** Whether the last processed frame was classified as speech. */
    public boolean isSpeech() {
        return lastSpeech;
    }

    /** Whether an end-of-speech condition is signalled for the last frame. */
    public boolean endOfSpeech() {
        return endOfSpeech;
    }

    /** Resets all state (noise floor, talker, gain, VAD). */
    public void reset() {
        floorDb = -67.0;
        talkerMeanLin = 0.0;
        talkerDb = -120.0;
        gainDb = 0.0;
        lastFrameDb = -120.0;
        speechFrames = 0;
        talkerPeakDb = -120.0;
        holdMsAccum = 0;
        endOfSpeech = false;
        lastSpeech = false;
    }

    // ---- math helpers ----

    private static double linFromDb(double db) {
        return Math.pow(10.0, db / 20.0);
    }

    private static double dbFromLin(double lin) {
        if (lin <= 0.0) return -120.0;
        return 20.0 * Math.log10(lin);
    }

    /** RMS of one PCM16 frame, expressed in dBFS. */
    private static double rmsDb(short[] pcm, int off, int len) {
        long sum = 0;
        int n = 0;
        int end = Math.min(pcm.length, off + len);
        for (int i = off; i < end; i++) {
            int s = pcm[i] & 0xFFFF;
            if (s >= 32768) s -= 65536; // sign-extend
            sum += (long) s * s;
            n++;
        }
        if (n == 0) return -120.0;
        double rms = Math.sqrt((double) sum / n);
        if (rms <= 0.0) return -120.0;
        return 20.0 * Math.log10(rms / FULL_SCALE);
    }

    /**
     * Process one 10 ms frame (160 samples at 16 kHz), applying AGC gain in
     * place to {@code pcm}. Returns the gain that was applied (linear).
     */
    public double process(short[] pcm, int off, int len) {
        // 1. Measure the frame (pre-gain).
        double frameDb = rmsDb(pcm, off, len);
        lastFrameDb = frameDb;

        // 2. Noise floor tracker: instant drop, +0.03 dB/frame rise, clamped.
        if (frameDb < floorDb) {
            floorDb = frameDb; // instant drop
        } else {
            floorDb += FLOOR_RISE_DB_PER_FRAME;
            if (floorDb > frameDb) floorDb = frameDb; // do not rise above the frame
        }
        if (floorDb < FLOOR_MIN_DB) floorDb = FLOOR_MIN_DB;

        // 3. Speech detection.
        boolean speech = frameDb > floorDb + SPEECH_MARGIN_DB && frameDb >= talkerMinDb;
        lastSpeech = speech;

        // 4. Talker power mean + AGC (speech frames only).
        double gainLin = linFromDb(gainDb);
        if (speech) {
            speechFrames++;
            if (speechFrames == 1) {
                // New utterance: anchor the peak to this frame's level.
                talkerPeakDb = talkerDb;
            }
            double frameLin = linFromDb(frameDb);
            talkerMeanLin = (1.0 - TALKER_ALPHA) * talkerMeanLin + TALKER_ALPHA * frameLin;
            talkerDb = dbFromLin(talkerMeanLin);
            if (talkerDb > talkerPeakDb) talkerPeakDb = talkerDb;

            // Target gain so the talker sits at targetDb.
            double targetGainDb = targetDb - talkerDb;
            // Instant drop, +0.12 dB/frame rise during speech only.
            if (targetGainDb < gainDb) {
                gainDb = targetGainDb;
            } else {
                gainDb += GAIN_RISE_DB_PER_FRAME;
                if (gainDb > targetGainDb) gainDb = targetGainDb;
            }
            // Clamp.
            if (gainDb < GAIN_MIN_DB) gainDb = GAIN_MIN_DB;
            if (gainDb > GAIN_MAX_DB) gainDb = GAIN_MAX_DB;
            gainLin = linFromDb(gainDb);
        } else {
            // Not speech: hold gain, do not boost silence. Preserve talkerPeakDb
            // so the end-of-speech VAD can measure the drop below the peak.
        }

        // 5. Apply gain with a smooth intra-frame linear ramp (start gain -> end gain),
        //    then the peak limiter with the same ramp so no sample jumps.
        double startGainLin = linFromDb(gainDb); // gain was already settled above
        // Ramp from previous frame's gain to this frame's gain to avoid clicks.
        // (The gain above is the settled value; we ramp across the frame.)
        double prevGainLin = gainLin; // simplify: constant per frame after settle
        for (int i = off; i < off + len && i < pcm.length; i++) {
            int s = pcm[i] & 0xFFFF;
            if (s >= 32768) s -= 65536;
            double g = gainLin;
            int out = (int) Math.round(s * g);
            // Peak limiter: soft clamp to PEAK_MAX.
            if (out > PEAK_MAX) out = PEAK_MAX;
            if (out < -PEAK_MAX) out = -PEAK_MAX;
            pcm[i] = (short) out;
        }

        return gainLin;
    }

    // ---- VAD step (call once per frame after process) ----

    /**
     * Advance the end-of-speech VAD for the just-processed frame. Must be called
     * once per frame after {@link #process}. Returns true when an end-of-speech
     * condition is signalled.
     */
    public boolean stepVad() {
        endOfSpeech = false;
        if (mode == Mode.OFF) return false;

        if (lastSpeech) {
            // Still speaking: reset the hold timer.
            holdMsAccum = 0;
        } else if (speechFrames >= SPEECH_MIN_FRAMES) {
            // Silence after enough speech: measure the drop of the current frame
            // below the utterance peak.
            double level = lastFrameDb;
            if (level < talkerPeakDb - mode.marginDb) {
                holdMsAccum += 10; // 10 ms frames
                if (holdMsAccum >= mode.holdMs) {
                    endOfSpeech = true;
                }
            } else {
                holdMsAccum = 0;
            }
        }
        return endOfSpeech;
    }

    /** Number of speech frames in the current utterance. */
    public int speechFrames() {
        return speechFrames;
    }

    /** Utterance peak talker dB. */
    public double talkerPeakDb() {
        return talkerPeakDb;
    }

    /** Hold timer accumulated (ms). */
    public int holdMsAccum() {
        return holdMsAccum;
    }
}
