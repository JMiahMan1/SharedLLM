package com.jarvisos.app;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertNull;
import static org.junit.Assert.assertTrue;

import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;

import org.junit.After;
import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.RuntimeEnvironment;
import org.robolectric.shadows.ShadowAudioTrack;

/**
 * The kiosk alarm must stay audible until someone stops it: the render thread
 * keeps writing chime PCM until {@link KioskAlarmPlayer#stop()} interrupts it,
 * and stop() clears the ringing state (timer id, ducking, wake lock). These
 * tests pin that contract with Robolectric's {@link ShadowAudioTrack}, which
 * records every buffer written to the track.
 */
@RunWith(RobolectricTestRunner.class)
public class KioskAlarmPlayerTest {

    @After
    public void tearDown() {
        ShadowAudioTrack.resetTest();
    }

    @Test
    public void alarm_keeps_writing_audio_until_stop() throws Exception {
        CountDownLatch firstWrite = new CountDownLatch(1);
        AtomicInteger writes = new AtomicInteger();
        ShadowAudioTrack.addAudioDataListener((track, data, format) -> {
            writes.incrementAndGet();
            firstWrite.countDown();
        });

        KioskAlarmPlayer player = new KioskAlarmPlayer(RuntimeEnvironment.getApplication());
        assertFalse(player.isRinging());

        player.start("timer-1", "Tea", "alarm");

        assertTrue(player.isRinging());
        assertEquals("timer-1", player.currentTimerId());
        assertTrue("alarm must ring (write audio) until stopped",
                firstWrite.await(10, TimeUnit.SECONDS));

        // The chime is a loop, not a one-shot: writes must continue while ringing.
        int atFirstWrite = writes.get();
        long deadline = System.currentTimeMillis() + 2_000;
        while (writes.get() == atFirstWrite && System.currentTimeMillis() < deadline) {
            Thread.sleep(20);
        }
        assertTrue("alarm must keep ringing until stopped, not stop after one chime",
                writes.get() > atFirstWrite);

        player.stop();

        assertFalse(player.isRinging());
        assertNull(player.currentTimerId());
        int atStop = writes.get();
        Thread.sleep(300);
        assertEquals("no audio may be written after stop", atStop, writes.get());
    }

    @Test
    public void starting_a_new_ring_replaces_the_previous_one() {
        KioskAlarmPlayer player = new KioskAlarmPlayer(RuntimeEnvironment.getApplication());

        player.start("timer-1", "Tea", "alarm");
        player.start("timer-2", "Laundry", "timer");

        assertTrue(player.isRinging());
        assertEquals("timer-2", player.currentTimerId());

        player.stop();

        assertFalse(player.isRinging());
        assertNull(player.currentTimerId());
    }

    @Test
    public void stop_without_start_is_harmless() {
        KioskAlarmPlayer player = new KioskAlarmPlayer(RuntimeEnvironment.getApplication());

        player.stop();

        assertFalse(player.isRinging());
        assertNull(player.currentTimerId());
    }
}