package com.jarvisos.app;

/**
 * Pure-Java send-spin media ducking: ramps output gain smoothly between 1.0f
 * (unducked) and {@code duckGain} per PCM block so ducking/unducking never
 * clicks or pops. Zero {@code android.*} imports: unit-testable on the host.
 */
public final class SendspinDuckingRules {

    /** Default duck gain: media sits at 20% while the assistant speaks. */
    public static final float DEFAULT_DUCK_GAIN = 0.20f;
    /** Lowest allowed gain (hard floor so ducked audio is never silent). */
    public static final float MIN_GAIN = 0.05f;
    /** Highest allowed gain. */
    public static final float MAX_GAIN = 1.0f;

    /** How fast gain moves per sample (fraction of the remaining distance). */
    private static final float RAMP_STEP = 0.002f;

    private float currentGain = 1.0f;
    private volatile float targetGain = 1.0f;
    private float duckGain = DEFAULT_DUCK_GAIN;

    public SendspinDuckingRules() {}

    public SendspinDuckingRules(float duckGain) {
        setDuckGain(duckGain);
    }

    /** Clamp {@code gain} into [MIN_GAIN, MAX_GAIN]. */
    public static float clampGain(float gain) {
        if (Float.isNaN(gain)) return 1.0f;
        if (gain < MIN_GAIN) return MIN_GAIN;
        if (gain > MAX_GAIN) return MAX_GAIN;
        return gain;
    }

    /** The gain the output will sit at while ducked. */
    public float getDuckGain() {
        return duckGain;
    }

    /** Set the duck gain, clamped. */
    public void setDuckGain(float duckGain) {
        this.duckGain = clampGain(duckGain);
    }

    /** Request a gain target: 1.0f = unducked, duckGain (or any value) = ducked. */
    public void setDucked(boolean active, float gain) {
        targetGain = active ? clampGain(gain) : 1.0f;
    }

    /** Whether we are mid-ramp (gain has not reached the target yet). */
    public boolean isRamping() {
        return Math.abs(currentGain - targetGain) > 1e-4f;
    }

    /**
     * Apply the current gain to one block of little-endian int16 PCM, advancing
     * the gain ramp one step per sample so transitions never click.
     *
     * @param pcm   the PCM16LE buffer
     * @param offset index of the first sample byte
     * @param length number of bytes (must be even)
     */
    public void applyPcm16Le(byte[] pcm, int offset, int length) {
        // Fast path: already at unity and staying there - zero-copy no-op.
        if (currentGain == 1.0f && targetGain == 1.0f) return;

        int end = offset + length;
        for (int i = offset; i < end; i += 2) {
            // Move currentGain one step toward targetGain.
            if (currentGain < targetGain) {
                currentGain += RAMP_STEP * (targetGain - currentGain);
                if (currentGain > targetGain) currentGain = targetGain;
            } else if (currentGain > targetGain) {
                currentGain -= RAMP_STEP * (currentGain - targetGain);
                if (currentGain < targetGain) currentGain = targetGain;
            }

            int sample = (pcm[i] & 0xFF) | ((pcm[i + 1] & 0xFF) << 8);
            if (sample >= 32768) sample -= 65536; // sign-extend
            int scaled = (int) (sample * currentGain);
            if (scaled > 32767) scaled = 32767;
            if (scaled < -32768) scaled = -32768;
            pcm[i] = (byte) (scaled & 0xFF);
            pcm[i + 1] = (byte) ((scaled >> 8) & 0xFF);
        }
    }

    /** Current instantaneous gain (for tests / telemetry). */
    public float currentGain() {
        return currentGain;
    }

    /** Target gain the ramp is heading toward. */
    public float targetGain() {
        return targetGain;
    }
}
