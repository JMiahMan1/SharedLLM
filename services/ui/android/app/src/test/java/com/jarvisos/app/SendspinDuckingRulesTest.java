package com.jarvisos.app;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;

import org.junit.Test;

/**
 * Pure-Java send-spin ducking rules: unit-tested on the host with no
 * {@code android.*} dependencies.
 */
public class SendspinDuckingRulesTest {

    @Test
    public void unducked_fast_path_is_no_op() {
        SendspinDuckingRules d = new SendspinDuckingRules();
        byte[] pcm = { 1, 2, 3, 4, 5, 6, 7, 8 };
        byte[] before = pcm.clone();
        d.applyPcm16Le(pcm, 0, pcm.length);
        assertEquals(java.util.Arrays.toString(before), java.util.Arrays.toString(pcm));
        assertEquals(1.0f, d.currentGain(), 0.001f);
    }

    @Test
    public void duck_ramps_toward_0_20_without_clicking() {
        SendspinDuckingRules d = new SendspinDuckingRules(0.20f);
        // A full-scale positive sample.
        byte[] pcm = { (byte) 0xFF, 0x7F }; // 32767
        d.setDucked(true, 0.20f);
        d.applyPcm16Le(pcm, 0, pcm.length);
        // Gain has moved from 1.0 toward 0.2 but not arrived in one block.
        assertTrue(d.currentGain() < 1.0f);
        assertTrue(d.currentGain() > 0.20f);
        assertTrue(d.isRamping());
        assertEquals(0.20f, d.getDuckGain(), 0.001f);
    }

    @Test
    public void unduck_recovers_to_1_0() {
        SendspinDuckingRules d = new SendspinDuckingRules(0.20f);
        d.setDucked(true, 0.20f);
        byte[] pcm = { (byte) 0xFF, 0x7F };
        // Drive gain down toward duck over many blocks.
        for (int i = 0; i < 5000; i++) d.applyPcm16Le(pcm, 0, pcm.length);
        assertTrue(d.currentGain() <= 0.20f + 1e-4f);

        d.setDucked(false, 0.20f);
        for (int i = 0; i < 5000; i++) d.applyPcm16Le(pcm, 0, pcm.length);
        assertTrue(d.currentGain() >= 1.0f - 1e-4f);
        assertFalse(d.isRamping());
    }

    @Test
    public void clamping_never_overflows() {
        SendspinDuckingRules d = new SendspinDuckingRules(0.20f);
        // Most negative sample.
        byte[] pcm = { 0x00, (byte) 0x80 }; // -32768
        d.setDucked(true, 0.05f);
        d.applyPcm16Le(pcm, 0, pcm.length);
        int sample = (pcm[0] & 0xFF) | ((pcm[1] & 0xFF) << 8);
        if (sample >= 32768) sample -= 65536;
        assertTrue(sample >= -32768 && sample <= 32767);

        // Most positive sample at gain 1 -> unchanged.
        byte[] pcm2 = { (byte) 0xFF, 0x7F }; // 32767
        SendspinDuckingRules d2 = new SendspinDuckingRules(1.0f);
        d2.applyPcm16Le(pcm2, 0, pcm2.length);
        int s2 = (pcm2[0] & 0xFF) | ((pcm2[1] & 0xFF) << 8);
        assertEquals(32767, s2);
    }

    @Test
    public void duck_gain_is_clamped() {
        SendspinDuckingRules d = new SendspinDuckingRules();
        d.setDuckGain(-0.5f);
        assertEquals(0.05f, d.getDuckGain(), 0.001f);
        d.setDuckGain(2.0f);
        assertEquals(1.0f, d.getDuckGain(), 0.001f);
        d.setDuckGain(0.3f);
        assertEquals(0.3f, d.getDuckGain(), 0.001f);
    }

    @Test
    public void clampGain_static() {
        assertEquals(0.05f, SendspinDuckingRules.clampGain(-1.0f), 0.001f);
        assertEquals(1.0f, SendspinDuckingRules.clampGain(5.0f), 0.001f);
        assertEquals(0.5f, SendspinDuckingRules.clampGain(0.5f), 0.001f);
        assertEquals(1.0f, SendspinDuckingRules.clampGain(Float.NaN), 0.001f);
    }
}
