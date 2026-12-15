package com.jarvisos.app;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;

import android.content.Intent;

import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.Robolectric;
import org.robolectric.RobolectricTestRunner;

import java.lang.reflect.Field;
import java.util.concurrent.atomic.AtomicBoolean;

/**
 * "Stop talking" in hands-free wake mode must end the turn the way a barge-in
 * does - back to waiting for the wake word, duck released, service still
 * alive - instead of only stopping the player: that left the turn stuck on
 * "speaking" with the speaker waiting on an empty queue, so the hands-free
 * microphone never listened again and the duck on the other devices was never
 * released.
 */
@RunWith(RobolectricTestRunner.class)
public class AssistStopSpeakingTest {

    private static Field field(Class<?> type, String name) throws Exception {
        Field field = type.getDeclaredField(name);
        field.setAccessible(true);
        return field;
    }

    private static Intent stopSpeaking(AssistService service) {
        Intent stop = new Intent(service, AssistService.class);
        stop.setAction(AssistService.ACTION_STOP_SPEAKING);
        return stop;
    }

    @Test
    public void stop_speaking_in_wake_mode_ends_the_turn_like_a_barge_in() throws Exception {
        AssistService service = Robolectric.setupService(AssistService.class);
        // Alive, hands-free, mid-answer: what the service looks like while it speaks.
        ((AtomicBoolean) field(AssistService.class, "alive").get(service)).set(true);
        field(AssistService.class, "wakeMode").setBoolean(service, true);
        field(AssistService.class, "state").set(null, AssistService.STATE_SPEAKING);
        // While Jarvis speaks, the other devices stay ducked.
        field(MediaPlaybackService.class, "desiredDucked").setBoolean(null, true);

        service.onStartCommand(stopSpeaking(service), 0, 1);

        // Back to waiting for the wake word, which the next question needs again,
        // and the duck is released so the peers can speak.
        assertEquals(AssistService.STATE_LISTENING, AssistService.state());
        assertFalse(field(AssistService.class, "wakeGranted").getBoolean(service));
        assertFalse(field(MediaPlaybackService.class, "desiredDucked").getBoolean(null));
    }

    @Test
    public void stop_speaking_outside_wake_mode_stops_the_service() throws Exception {
        AssistService service = Robolectric.setupService(AssistService.class);
        ((AtomicBoolean) field(AssistService.class, "alive").get(service)).set(true);
        field(AssistService.class, "state").set(null, AssistService.STATE_SPEAKING);

        service.onStartCommand(stopSpeaking(service), 0, 1);

        // The turn is over, not reopened: the service stops, so nothing re-opens
        // a listening state.
        assertEquals(AssistService.STATE_SPEAKING, AssistService.state());
    }
}
