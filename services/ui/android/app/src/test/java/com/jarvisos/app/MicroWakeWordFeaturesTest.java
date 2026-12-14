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
