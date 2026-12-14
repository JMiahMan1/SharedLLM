package com.jarvisos.app;

/**
 * Pure-Java 16 kHz audio frame preprocessor for the micro wake-word model.
 *
 * <p>Computes a 40-channel log-mel filterbank per 30 ms frame (480 samples, 10 ms
 * hop = 160 samples) with a Hann window, a radix-2 512-point FFT, 40 triangular
 * mel bins spanning 125-7500 Hz, and log-energy output quantized to int8 / uint8 /
 * float32 to match the TFLite model's input tensor (queried dynamically by
 * {@link MicroWakeWordDetector}).
 *
 * <p>Zero {@code android.*} imports: pure Java, unit-tested on the host.
 */
public final class MicroWakeWordFeatures {

    /** Audio sample rate (Hz). */
    public static final int SAMPLE_RATE = 16000;

    /** Analysis window: 30 ms = 480 samples at 16 kHz. */
    public static final int FRAME_SIZE = 480;
    /** Hop: 10 ms = 160 samples at 16 kHz. */
    public static final int HOP_SIZE = 160;

    /** FFT size (radix-2, next pow2 >= FRAME_SIZE). */
    public static final int FFT_SIZE = 512;

    /** Number of mel filterbank channels. */
    public static final int MEL_BINS = 40;

    /** Mel low / high frequency (Hz). */
    public static final double MEL_MIN_HZ = 125.0;
    public static final double MEL_MAX_HZ = 7500.0;

    /** Quantization schemes the TFLite micro model input tensor may declare. */
    public enum Quantization { INT8, UINT8, FLOAT32 }

    /**
     * The ESPHome microWakeWord v2 frontend trains on float features in the range
     * {@code [0, 26]}. log-mel output from this processor is shifted by this
     * offset (and clamped) so that {@link #quantize(float[], Quantization, double, int)}
     * with the model's real scale/zero-point lands squarely in the trained dynamic
     * range (INT8 {@code [-128, 127]} for {@code scale=0.10196078568696976, zp=-128}).
     */
    public static final float FEATURE_OFFSET = 13.0f;

    /** Trained dynamic range ceiling (ESPHome micro_frontend output ceiling). */
    public static final float FEATURE_MAX = 26.0f;

    private final boolean useHann;
    private final double[] window;
    private final double[][] melFilterbank;
    private final double[] melLowerFreq;
    private final double[] melUpperFreq;
    private final int[] melBinStart;
    private final int[] melBinEnd;

    /** Floor for log-mel (avoids log(0)), in dB below the max. */
    private static final double LOG_FLOOR_DB = -50.0;

    /** Creates a features processor with a Hann window. */
    public MicroWakeWordFeatures() {
        this(true);
    }

    public MicroWakeWordFeatures(boolean useHann) {
        this.useHann = useHann;
        this.window = new double[FRAME_SIZE];
        for (int i = 0; i < FRAME_SIZE; i++) {
            // Hann window: 0.5 * (1 - cos(2*pi*i/(N-1)))
            window[i] = 0.5 * (1.0 - Math.cos(2.0 * Math.PI * i / (FRAME_SIZE - 1)));
        }
        double[] filterbank = new double[MEL_BINS * FFT_SIZE / 2 + 1];
        this.melFilterbank = new double[MEL_BINS][];
        this.melLowerFreq = new double[MEL_BINS];
        this.melUpperFreq = new double[MEL_BINS];
        this.melBinStart = new int[MEL_BINS];
        this.melBinEnd = new int[MEL_BINS];
        buildMelFilterbank(filterbank);
    }

    /* ---------------------------------------------------------------- mel */

    private static double hzToMel(double hz) {
        return 1127.0 * Math.log(1.0 + hz / 700.0);
    }

    private static double melToHz(double mel) {
        return 700.0 * (Math.exp(mel / 1127.0) - 1.0);
    }

    private void buildMelFilterbank(double[] scratch) {
        double melMin = hzToMel(MEL_MIN_HZ);
        double melMax = hzToMel(MEL_MAX_HZ);
        double[] melPoints = new double[MEL_BINS + 2];
        for (int i = 0; i < melPoints.length; i++) {
            melPoints[i] = melMin + (melMax - melMin) * i / (MEL_BINS + 1);
        }
        double[] hzPoints = new double[melPoints.length];
        for (int i = 0; i < hzPoints.length; i++) {
            hzPoints[i] = melToHz(melPoints[i]);
        }
        int nfft = FFT_SIZE / 2 + 1;
        double freqRes = (double) SAMPLE_RATE / FFT_SIZE;
        for (int m = 0; m < MEL_BINS; m++) {
            double fLeft = hzPoints[m];
            double fCenter = hzPoints[m + 1];
            double fRight = hzPoints[m + 2];
            melLowerFreq[m] = fLeft;
            melUpperFreq[m] = fRight;
            int start = (int) Math.floor(fLeft / freqRes);
            int end = (int) Math.floor(fRight / freqRes);
            if (start < 0) start = 0;
            if (end > nfft - 1) end = nfft - 1;
            melBinStart[m] = start;
            melBinEnd[m] = end;
            double[] filters = new double[nfft];
            for (int k = start; k <= end; k++) {
                double f = k * freqRes;
                double w;
                if (f > fLeft && f <= fCenter) {
                    w = (f - fLeft) / (fCenter - fLeft);
                } else if (f > fCenter && f < fRight) {
                    w = (fRight - f) / (fRight - fCenter);
                } else {
                    w = 0.0;
                }
                filters[k] = w;
            }
            melFilterbank[m] = filters;
        }
    }

    /* ---------------------------------------------------------------- frame */

    /**
     * Compute one feature frame from {@code pcm} (PCM16, {@link #FRAME_SIZE}
     * samples starting at {@code off}).
     *
     * @param pcm   PCM16 mono samples
     * @param off   offset into pcm
     * @param q     desired quantization of the output
     * @return a float[MEL_BINS] of log-mel energies (caller quantizes), or null
     *          when there aren't enough samples
     */
    public float[] computeFrame(short[] pcm, int off, Quantization q) {
        if (pcm == null || off + FRAME_SIZE > pcm.length) return null;
        // 1. Apply window + convert to double.
        double[] frame = new double[FFT_SIZE];
        double maxAbs = 0.0;
        for (int i = 0; i < FRAME_SIZE; i++) {
            double s = pcm[off + i] / 32768.0;
            frame[i] = s * window[i];
            if (Math.abs(s) > maxAbs) maxAbs = Math.abs(s);
        }
        // 2. Radix-2 512 FFT -> power spectrum.
        double[] mag = fftPower(frame);
        // 3. Mel filterbank energies.
        double[] melEnergies = new double[MEL_BINS];
        double maxEnergy = 0.0;
        for (int m = 0; m < MEL_BINS; m++) {
            double e = 0.0;
            double[] filt = melFilterbank[m];
            for (int k = 0; k < filt.length; k++) {
                e += mag[k] * filt[k];
            }
            if (e < 1e-12) e = 1e-12;
            melEnergies[m] = e;
            if (e > maxEnergy) maxEnergy = e;
        }
        // 4. Log-mel, floored relative to max, then shifted/clamped into the
        //    ESPHome-trained dynamic range [0, 26] so quantization with the model's
        //    real scale/zero-point lands squarely in INT8 [-128, 127].
        float[] out = new float[MEL_BINS];
        double floor = Math.log10(maxEnergy) - LOG_FLOOR_DB / 20.0;
        for (int m = 0; m < MEL_BINS; m++) {
            double v = Math.log10(melEnergies[m]);
            if (v < floor) v = floor;
            out[m] = (float) Math.max(0.0, Math.min(FEATURE_MAX, v + FEATURE_OFFSET));
        }
        return out;
    }

    /**
     * Quantize a float log-mel frame into the model's input tensor layout.
     *
     * @param frame float[MEL_BINS] log-mel output from {@link #computeFrame}
     * @param q     target quantization
     * @param scale / zero-point when quantized (ignored for FLOAT32)
     * @return byte[] (INT8/UINT8) or float[] (FLOAT32) - Object return for simplicity
     */
    public Object quantize(float[] frame, Quantization q, double scale, int zeroPoint) {
        switch (q) {
            case FLOAT32:
                return frame.clone();
            case INT8: {
                byte[] out = new byte[frame.length];
                for (int i = 0; i < frame.length; i++) {
                    double v = frame[i] / scale + zeroPoint;
                    if (v > 127) v = 127;
                    if (v < -128) v = -128;
                    out[i] = (byte) Math.round(v);
                }
                return out;
            }
            case UINT8: {
                byte[] out = new byte[frame.length];
                for (int i = 0; i < frame.length; i++) {
                    double v = frame[i] / scale + zeroPoint;
                    if (v > 255) v = 255;
                    if (v < 0) v = 0;
                    out[i] = (byte) Math.round(v);
                }
                return out;
            }
            default:
                return frame.clone();
        }
    }

    /* ---------------------------------------------------------------- FFT */

    /** Radix-2 decimation-in-time FFT, in place on real/imag arrays (size must be pow2). */
    private static double[] fftPower(double[] real) {
        int n = real.length;
        double[] imag = new double[n];
        // bit-reversal permutation
        int j = 0;
        for (int i = 0; i < n; i++) {
            if (i < j) {
                double t = real[i]; real[i] = real[j]; real[j] = t;
                t = imag[i]; imag[i] = imag[j]; imag[j] = t;
            }
            int m = n >> 1;
            while (m >= 1 && j >= m) {
                j -= m;
                m >>= 1;
            }
            j += m;
        }
        // butterflies
        for (int len = 2; len <= n; len <<= 1) {
            double ang = -2 * Math.PI / len;
            double wlenReal = Math.cos(ang);
            double wlenImag = Math.sin(ang);
            for (int i = 0; i < n; i += len) {
                double wReal = 1.0, wImag = 0.0;
                int half = len >> 1;
                for (int k = 0; k < half; k++) {
                    int i1 = i + k;
                    int i2 = i1 + half;
                    double uReal = real[i1];
                    double uImag = imag[i1];
                    double tReal = real[i2] * wReal - imag[i2] * wImag;
                    double tImag = real[i2] * wImag + imag[i2] * wReal;
                    real[i1] = uReal + tReal;
                    imag[i1] = uImag + tImag;
                    real[i2] = uReal - tReal;
                    imag[i2] = uImag - tImag;
                    // rotate w
                    double nr = wReal * wlenReal - wImag * wlenImag;
                    double ni = wReal * wlenImag + wImag * wlenReal;
                    wReal = nr; wImag = ni;
                }
            }
        }
        // power spectrum for first n/2+1 bins
        double[] power = new double[n / 2 + 1];
        for (int k = 0; k <= n / 2; k++) {
            power[k] = real[k] * real[k] + imag[k] * imag[k];
        }
        return power;
    }
}
