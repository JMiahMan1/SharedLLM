package com.jarvisos.app;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;

import android.content.Intent;

import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.Robolectric;
import org.robolectric.RobolectricTestRunner;

import java.lang.reflect.Field;
import java.lang.reflect.Method;
import java.util.Deque;
import java.util.List;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicInteger;

/**
 * A cut answer must be cut whole. "Stop talking" in hands-free wake mode has to
 * end the turn the way a barge-in does - back to waiting for the wake word,
 * duck released, service still alive - instead of only stopping the player:
 * that left the turn stuck on "speaking" with the speaker waiting on an empty
 * queue, so the hands-free microphone never listened again and the duck on the
 * other devices was never released. And both "stop talking" and barge-in must
 * end the rest of the answer, not just the current line: sentences still
 * queued, callbacks of the live stream, and a line whose network fetch is
 * still in flight all kept talking over what was said next.
 */
@RunWith(RobolectricTestRunner.class)
public class AssistStopSpeakingTest {

    private static Field field(Class<?> type, String name) throws Exception {
        Field field = type.getDeclaredField(name);
        field.setAccessible(true);
        return field;
    }

    private static Method method(Class<?> type, String name, Class<?>... params) throws Exception {
        Method method = type.getDeclaredMethod(name, params);
        method.setAccessible(true);
        return method;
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

    @Test
    public void cut_answer_drops_queued_sentences_and_moves_the_generation_on() throws Exception {
        AssistService service = Robolectric.setupService(AssistService.class);
        ((AtomicBoolean) field(AssistService.class, "alive").get(service)).set(true);
        // Mid-answer: two sentences queued that have not been said yet, the
        // stream finished, and a callback of that stream holding the
        // generation it was created under.
        Deque<String> sentences = (Deque<String>) field(AssistService.class, "sentences").get(service);
        sentences.addLast("first");
        sentences.addLast("second");
        field(AssistService.class, "streamDone").setBoolean(service, true);
        int gen = ((AtomicInteger) field(AssistService.class, "answerGen").get(service)).get();

        service.cutAnswer();

        // The queue is gone and the stream is live again, and the old stream's
        // generation is stale: its late sentence() and done() callbacks queue
        // nothing, so the answer stays cut.
        assertTrue(sentences.isEmpty());
        assertFalse(field(AssistService.class, "streamDone").getBoolean(service));
        assertFalse(VoiceTurnRules.answerStreamCurrent(
                gen, ((AtomicInteger) field(AssistService.class, "answerGen").get(service)).get()));
    }

    /** A line fetch that stalls the way the network does, so the cut can land mid-flight. */
    private static class FetchWaitsVoice implements AssistService.LineVoice {
        final AtomicInteger fetches = new AtomicInteger();
        final CountDownLatch firstFetchStarted = new CountDownLatch(1);
        final CountDownLatch firstFetchReturned = new CountDownLatch(1);
        final CountDownLatch secondFetchStarted = new CountDownLatch(1);
        final CountDownLatch releaseFirstFetch = new CountDownLatch(1);

        @Override
        public byte[] speak(String line) throws Exception {
            if (fetches.incrementAndGet() == 1) {
                firstFetchStarted.countDown();
                // The network is slow: the cut happens while this is in flight.
                releaseFirstFetch.await(10, TimeUnit.SECONDS);
                firstFetchReturned.countDown();
                return VoiceWav.wav(new byte[320], VoiceTurnRules.RATE);
            }
            // A later fetch returns nothing playable: the test only needs to
            // know the speaker loop came back around and has judged the first
            // line, and that this one did not play either.
            secondFetchStarted.countDown();
            return new byte[0];
        }
    }

    @Test
    public void a_line_whose_fetch_finishes_after_the_cut_is_not_played() throws Exception {
        AssistService service = Robolectric.setupService(AssistService.class);
        ((AtomicBoolean) field(AssistService.class, "alive").get(service)).set(true);
        // Statics leak between tests in this class, and while a line's fetch
        // is in flight the service is thinking, not speaking: set it so the
        // final assertion means "the cut line never started playing".
        field(AssistService.class, "state").set(null, AssistService.STATE_THINKING);
        FetchWaitsVoice voice = new FetchWaitsVoice();
        field(AssistService.class, "lineVoice").set(service, voice);
        List<String> said = new CopyOnWriteArrayList<>();
        AssistService.Listener listener = (type, text, level) -> {
            if (AssistService.EV_SENTENCE.equals(type)) said.add(text);
        };
        AssistService.addListener(listener);
        try {
            speakAfterCut(service, voice, said);
        } finally {
            // The listener is static and the speaker thread runs while alive:
            // neither may outlive this test.
            AssistService.removeListener(listener);
            ((AtomicBoolean) field(AssistService.class, "alive").get(service)).set(false);
        }
    }

    private static void speakAfterCut(AssistService service, FetchWaitsVoice voice, List<String> said)
            throws Exception {
        method(AssistService.class, "startSpeaker").invoke(service);

        // A sentence is queued while nothing plays: the speaker polls it and
        // its fetch starts.
        method(AssistService.class, "queue", String.class).invoke(service, "late line");
        assertTrue(voice.firstFetchStarted.await(5, TimeUnit.SECONDS));

        // The answer is cut while that fetch is still in flight.
        service.cutAnswer();
        voice.releaseFirstFetch.countDown();
        assertTrue(voice.firstFetchReturned.await(5, TimeUnit.SECONDS));

        // More work arrives, so the speaker loop has come back around and has
        // already judged the fetched line.
        method(AssistService.class, "queue", String.class).invoke(service, "next");
        assertTrue(voice.secondFetchStarted.await(5, TimeUnit.SECONDS));

        // The fetch landed after the cut: the line must not play or be
        // announced, and the new question is heard instead.
        assertEquals(0, field(AssistService.class, "spoken").getInt(service));
        assertTrue(said.isEmpty());
        assertFalse(AssistService.STATE_SPEAKING.equals(AssistService.state()));
    }
}
