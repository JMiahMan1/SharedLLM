package com.jarvisos.app;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertNotNull;
import static org.junit.Assert.assertNull;
import static org.junit.Assert.assertTrue;

import android.content.Context;
import android.content.Intent;
import java.lang.reflect.Field;
import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.RuntimeEnvironment;
import org.robolectric.Shadows;
import org.robolectric.shadows.ShadowApplication;

/**
 * The swipe-away hand-off (P8-T2 real-phone check): when the foreground media
 * service is already running, {@link MediaPlaybackService#handOff} must
 * dispatch in-process rather than asking Android to start the service again.
 *
 * <p>A background {@code startForegroundService}/{@code startService} call is
 * what Android 8+/12+ can refuse while the task is being removed, which is how
 * the music could stop on a real phone. When no instance exists (a fresh
 * process) the intent path is the only way in, so it must still start the
 * service.
 */
@RunWith(RobolectricTestRunner.class)
public class MediaHandOffTest {

    private final Context context = RuntimeEnvironment.getApplication();

    private static void setStatic(String name, Object value) throws Exception {
        Field f = MediaPlaybackService.class.getDeclaredField(name);
        f.setAccessible(true);
        f.set(null, value);
    }

    private static Object getStatic(String name) throws Exception {
        Field f = MediaPlaybackService.class.getDeclaredField(name);
        f.setAccessible(true);
        return f.get(null);
    }

    /** Nothing was playing on the web player: handOff must not start anything. */
    @Test
    public void aStoppedWebPlayerStartsNothing() throws Exception {
        setStatic("lastPlaying", false);
        setStatic("nativePlayer", null);
        ShadowApplication shadow = Shadows.shadowOf(RuntimeEnvironment.getApplication());
        shadow.clearNextStartedService();

        MediaPlaybackService.handOff(context);

        assertNull("an idle player must not start the service", shadow.getNextStartedService());
    }

    /** A live service is used in process; no start intent is sent. */
    @Test
    public void aRunningInstanceIsUsedWithoutStartingTheService() throws Exception {
        MediaPlaybackService service = org.robolectric.Robolectric
                .buildService(MediaPlaybackService.class)
                .create()
                .get();
        assertEquals(service, getStatic("instance"));

        setStatic("lastPlaying", true);
        setStatic("lastPlayerId", "4024");
        setStatic("lastPlayerName", "Alex's Web Player (Mobile)");
        setStatic("nativePlayer", null);
        ShadowApplication shadow = Shadows.shadowOf(RuntimeEnvironment.getApplication());
        shadow.clearNextStartedService();
        // The hand-off posts its work to the main looper; run it now.
        org.robolectric.shadows.ShadowLooper.idleMainLooper();

        MediaPlaybackService.handOff(context);
        org.robolectric.shadows.ShadowLooper.idleMainLooper();

        assertNull("the running service handles the hand-off in process",
                shadow.getNextStartedService());
    }

    /** No instance (fresh process): the native start intent is still sent. */
    @Test
    public void aMissingInstanceFallsBackToStartingTheService() throws Exception {
        setStatic("instance", null);
        setStatic("lastPlaying", true);
        setStatic("lastPlayerId", "4024");
        setStatic("lastPlayerName", "Alex's Web Player (Mobile)");
        setStatic("nativePlayer", null);
        ShadowApplication shadow = Shadows.shadowOf(RuntimeEnvironment.getApplication());
        shadow.clearNextStartedService();

        MediaPlaybackService.handOff(context);

        Intent started = shadow.getNextStartedService();
        assertNotNull("a fresh process needs the service start intent", started);
        assertEquals(MediaPlaybackService.class.getName(), started.getComponent().getClassName());
        assertEquals("native", started.getAction());
        assertEquals("4024", started.getStringExtra("playerId"));
        assertEquals("Alex's Web Player (Mobile)", started.getStringExtra("playerName"));
        assertTrue(MediaPlaybackService.class.getName().endsWith("MediaPlaybackService"));
    }
}
