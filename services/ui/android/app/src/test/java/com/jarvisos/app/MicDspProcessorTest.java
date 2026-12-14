package com.jarvisos.app;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;

import org.junit.Test;

/**
 * Pure-Java tests for {@link MicDspProcessor}: AGC boost, silence gating, peak
 * limiting, and the adaptive talker-margin end-of-speech VAD.
 */
public class MicDspProcessorTest {

    /** A 10 ms frame of constant-amplitude PCM16 (RMS == amplitude). */
    private static short[] toneFrame(int amplitude) {
        short[] pcm = new short[MicDspProcessor.FRAME_SAMPLES];
        for (int i = 0; i < pcm.length; i++) pcm[i] = (short) amplitude;
        return pcm;
    }

    /** dBFS of a constant-amplitude frame. */
    private static double dbOf(int amplitude) {
        return 20.0 * Math.log10(amplitude / 32768.0);
    }

    @Test
    public void agc_boosts_quiet_speech_toward_target() {
        MicDspProcessor dsp = new MicDspProcessor();
        dsp.setTargetDb(-26.0);
        // Each iteration is a fresh -40 dBFS frame (real mic frames are never
        // pre-amplified by a previous call).
        for (int i = 0; i < 400; i++) {
            dsp.process(toneFrame(328), 0, MicDspProcessor.FRAME_SAMPLES);
            dsp.stepVad();
        }
        // Talker power mean tracks the input level (~-40 dBFS); gain rises
        // toward +14 dB so the output would sit at the -26 dBFS target.
        assertTrue(dsp.talkerDb() > -42.0 && dsp.talkerDb() < -38.0);
        assertTrue(dsp.currentGainDb() > 10.0 && dsp.currentGainDb() < 18.0);
        assertTrue(dsp.isSpeech());
    }

    @Test
    public void agc_does_not_boost_silence() {
        MicDspProcessor dsp = new MicDspProcessor();
        short[] silence = new short[MicDspProcessor.FRAME_SAMPLES];
        for (int i = 0; i < 100; i++) dsp.process(silence, 0, silence.length);
        // Gain must not rise for silence: no speech, no boost.
        assertEquals(0.0, dsp.currentGainDb(), 0.01);
        assertFalse(dsp.isSpeech());
    }

    @Test
    public void peak_limiter_clamps_to_peak_max() {
        MicDspProcessor dsp = new MicDspProcessor();
        // Very loud frame: amplitude 32000 (~ -0.2 dBFS), gain ~0.
        short[] pcm = toneFrame(32000);
        dsp.process(pcm, 0, pcm.length);
        for (short s : pcm) {
            assertTrue("sample " + s + " exceeds PEAK_MAX", s <= MicDspProcessor.PEAK_MAX);
            assertTrue("sample " + s + " below -PEAK_MAX", s >= -MicDspProcessor.PEAK_MAX);
        }
    }

    @Test
    public void vad_end_of_speech_only_after_300ms_and_hold() {
        MicDspProcessor dsp = new MicDspProcessor(MicDspProcessor.Mode.NORMAL);
        // 9 dB margin, 700 ms hold; SPEECH_MIN_FRAMES = 30 (300 ms).
        short[] speech = toneFrame(2000); // ~ -24 dBFS, above floor+margin
        short[] quiet = toneFrame(200);   // ~ -44 dBFS, well below peak - margin

        // Utterance: 40 frames of speech (> 300 ms minimum).
        for (int i = 0; i < 40; i++) dsp.process(speech, 0, speech.length);
        assertTrue(dsp.speechFrames() >= MicDspProcessor.SPEECH_MIN_FRAMES);
        assertFalse(dsp.endOfSpeech()); // not yet: no silence hold

        // Silence below (peak - 9 dB) for 700 ms = 70 frames -> end of speech.
        boolean triggered = false;
        for (int i = 0; i < 80; i++) {
            dsp.process(quiet, 0, quiet.length);
            dsp.stepVad();
            if (dsp.endOfSpeech()) { triggered = true; break; }
        }
        assertTrue(triggered);
    }

    @Test
    public void vad_does_not_trigger_before_300ms_speech() {
        MicDspProcessor dsp = new MicDspProcessor(MicDspProcessor.Mode.AGGRESSIVE);
        // AGGRESSIVE: 6 dB margin, 450 ms hold; still need 300 ms speech first.
        short[] speech = toneFrame(3000); // ~ -20.7 dBFS
        short[] quiet = toneFrame(100);   // ~ -50 dBFS
        for (int i = 0; i < 20; i++) { // only 200 ms speech < 300 ms minimum
            dsp.process(speech, 0, speech.length);
        }
        assertTrue(dsp.speechFrames() < MicDspProcessor.SPEECH_MIN_FRAMES);
        for (int i = 0; i < 50; i++) {
            dsp.process(quiet, 0, quiet.length);
            dsp.stepVad();
            assertFalse(dsp.endOfSpeech()); // too little speech to end
        }
    }

    @Test
    public void snr_db100_positive_when_speech_above_floor() {
        MicDspProcessor dsp = new MicDspProcessor();
        short[] speech = toneFrame(2000);
        dsp.process(speech, 0, speech.length);
        dsp.stepVad();
        assertTrue(dsp.snrDb100() > 0);
    }

    @Test
    public void mode_off_disables_vad() {
        MicDspProcessor dsp = new MicDspProcessor(MicDspProcessor.Mode.OFF);
        short[] speech = toneFrame(2000);
        for (int i = 0; i < 100; i++) {
            dsp.process(speech, 0, speech.length);
            dsp.stepVad();
            assertFalse(dsp.endOfSpeech());
        }
    }
}
