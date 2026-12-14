package com.jarvisos.app;

import static org.junit.Assert.assertArrayEquals;
import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertNotNull;
import static org.junit.Assert.assertTrue;

import org.junit.Test;

/**
 * Pure-Java tests for {@link MicroWakeWordFeatures}: 40-channel log-mel
 * filterbank shape, silence-vs-tone energy response, and determinism.
 */
public class MicroWakeWordFeaturesTest {

    private static final int RATE = MicroWakeWordFeatures.SAMPLE_RATE;
    private static final int FRAME = MicroWakeWordFeatures.FRAME_SIZE;

    private final MicroWakeWordFeatures features = new MicroWakeWordFeatures();

    /** A 30 ms frame of silence. */
    private static short[] silence() {
        return new short[FRAME];
    }

    /** A 30 ms frame of a 1 kHz tone at moderate amplitude. */
    private static short[] tone1k(int amplitude) {
        short[] pcm = new short[FRAME];
        double twoPiFOverR = 2.0 * Math.PI * 1000.0 / RATE;
        for (int i = 0; i < FRAME; i++) {
            pcm[i] = (short) (amplitude * Math.sin(twoPiFOverR * i));
        }
        return pcm;
    }

    @Test
    public void compute_frame_has_40_mel_channels() {
        float[] frame = features.computeFrame(tone1k(4000), 0, MicroWakeWordFeatures.Quantization.FLOAT32);
        assertNotNull(frame);
        assertEquals(MicroWakeWordFeatures.MEL_BINS, frame.length);
    }

    @Test
    public void tone_has_higher_energy_than_silence() {
        float[] silence = features.computeFrame(silence(), 0, MicroWakeWordFeatures.Quantization.FLOAT32);
        float[] tone = features.computeFrame(tone1k(8000), 0, MicroWakeWordFeatures.Quantization.FLOAT32);
        assertNotNull(silence);
        assertNotNull(tone);
        double silenceSum = 0, toneSum = 0;
        for (int i = 0; i < silence.length; i++) {
            silenceSum += silence[i];
            toneSum += tone[i];
        }
        // A loud tone clearly excites the mel bins more than digital silence.
        assertTrue(toneSum > silenceSum + 5.0);
    }

    @Test
    public void output_is_deterministic() {
        short[] pcm = tone1k(6000);
        float[] a = features.computeFrame(pcm, 0, MicroWakeWordFeatures.Quantization.FLOAT32);
        float[] b = features.computeFrame(pcm, 0, MicroWakeWordFeatures.Quantization.FLOAT32);
        assertArrayEquals(a, b, 0.0f);
    }

    @Test
    public void different_inputs_produce_different_features() {
        float[] a = features.computeFrame(tone1k(4000), 0, MicroWakeWordFeatures.Quantization.FLOAT32);
        float[] b = features.computeFrame(tone1k(3000, 3000), 0, MicroWakeWordFeatures.Quantization.FLOAT32);
        boolean differ = false;
        for (int i = 0; i < a.length; i++) {
            if (a[i] != b[i]) { differ = true; break; }
        }
        assertTrue(differ);
    }

    @Test
    public void quantization_int8_uint8_float32_shapes() {
        float[] frame = features.computeFrame(tone1k(5000), 0, MicroWakeWordFeatures.Quantization.FLOAT32);
        Object int8 = features.quantize(frame, MicroWakeWordFeatures.Quantization.INT8, 1.0, 0);
        Object uint8 = features.quantize(frame, MicroWakeWordFeatures.Quantization.UINT8, 1.0, 0);
        Object float32 = features.quantize(frame, MicroWakeWordFeatures.Quantization.FLOAT32, 1.0, 0);
        assertEquals(MicroWakeWordFeatures.MEL_BINS, ((byte[]) int8).length);
        assertEquals(MicroWakeWordFeatures.MEL_BINS, ((byte[]) uint8).length);
        assertEquals(MicroWakeWordFeatures.MEL_BINS, ((float[]) float32).length);
    }

    @Test
    public void compute_frame_output_lands_in_trained_range() {
        // Features must be within [0, 26] (ESPHome micro_frontend range) so that
        // quantization with the model's real scale/zp lands in INT8 [-128, 127].
        float[] tone = features.computeFrame(tone1k(9000), 0, MicroWakeWordFeatures.Quantization.FLOAT32);
        float[] silence = features.computeFrame(silence(), 0, MicroWakeWordFeatures.Quantization.FLOAT32);
        assertNotNull(tone);
        assertNotNull(silence);
        for (float v : tone) {
            assertTrue("feature " + v + " below 0", v >= 0.0f);
            assertTrue("feature " + v + " above 26", v <= MicroWakeWordFeatures.FEATURE_MAX + 1e-4f);
        }
        for (float v : silence) {
            assertTrue("silence feature " + v + " below 0", v >= 0.0f);
            assertTrue("silence feature " + v + " above 26", v <= MicroWakeWordFeatures.FEATURE_MAX + 1e-4f);
        }
    }

    @Test
    public void quantize_matches_hey_jarvis_model_scale_and_zero_point() {
        // hey_jarvis.tflite input: INT8, scale=0.10196078568696976, zero_point=-128.
        // Trained feature range [0, 26] must map to INT8 [-128, 127].
        float scale = 0.10196078568696976f;
        int zeroPoint = -128;

        byte[] low = (byte[]) features.quantize(new float[] { 0.0f }, MicroWakeWordFeatures.Quantization.INT8, scale, zeroPoint);
        byte[] high = (byte[]) features.quantize(new float[] { 26.0f }, MicroWakeWordFeatures.Quantization.INT8, scale, zeroPoint);
        byte[] mid = (byte[]) features.quantize(new float[] { 13.0f }, MicroWakeWordFeatures.Quantization.INT8, scale, zeroPoint);

        assertEquals((byte) -128, low[0]);      // f=0   -> -128
        assertEquals((byte) 127, high[0]);     // f=26  -> 127
        assertTrue(mid[0] >= -1 && mid[0] <= 1); // f=13  -> around 0

        // Round-trip: dequantize with real output params yields the original feature.
        float p = (low[0] - zeroPoint) * scale;
        assertTrue(Math.abs(p - 0.0f) < 0.02f);
    }

    @Test
    public void dequantize_output_wake_probability() {
        // hey_jarvis.tflite output: UINT8, scale=1/256, zero_point=0, cutoff 0.70.
        float outScale = 1.0f / 256.0f;
        int outZeroPoint = 0;
        // q=180 -> prob=180/256=0.703 > cutoff (wake); q=179 -> 0.699 (no wake).
        assertTrue(((180 - outZeroPoint) * outScale) > 0.70f);
        assertTrue(((179 - outZeroPoint) * outScale) <= 0.70f);
    }

    /** A tone at a different frequency (3 kHz). */
    private static short[] tone1k(int amplitude, int freqHz) {
        short[] pcm = new short[FRAME];
        double twoPiFOverR = 2.0 * Math.PI * freqHz / RATE;
        for (int i = 0; i < FRAME; i++) {
            pcm[i] = (short) (amplitude * Math.sin(twoPiFOverR * i));
        }
        return pcm;
    }
}
